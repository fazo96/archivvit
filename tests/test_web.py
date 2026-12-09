import json

import pytest

from archivvit import config
from archivvit.parse import Comment, Post
from archivvit.store import Store
from archivvit.web import Renderer, create_app


def post(pid, **kw):
    base = dict(id=pid, subreddit="NixOS", title=f"Post {pid}", author="alice", score=10, upvote_ratio=0.95,
                comment_count=2, created="2026-10-22T10:49:35.188000+0000", post_type="text",
                permalink=f"/r/NixOS/comments/{pid[3:]}/post/", url=None, domain="self.NixOS", flair="Help")
    return Post(**{**base, **kw})


def comment(cid, parent=None, score=1, body="<p>hi</p>"):
    return Comment(id=cid, post_id="t3_aaa", parent_id=parent, depth=0, author="bob", score=score,
                   created="2026-10-22T11:00:00.000000+0000", permalink=None, body_html=body)


@pytest.fixture
def client(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"subreddits": ["NixOS", "linux", "empty"]}))
    s = Store(config.load(tmp_path).db_path)
    s.record_hot("NixOS", [post("t3_aaa"), post("t3_bbb", title="Second <b>post</b>")])
    s.record_hot("linux", [post("t3_lll", subreddit="linux", title="Linux first", score=9000,
                                permalink="/r/linux/comments/lll/post/")])
    s.record_thread(
        post("t3_aaa", body_html='<p>see <a href="/r/NixOS/comments/bbb/x/">this</a> and '
                                 '<a href="/u/carol">carol</a><script>alert(1)</script></p>'),
        "t3_aaa",
        [comment("t1_a", score=5, body="<p>five</p>"), comment("t1_b", parent="t1_a", body="<p>reply</p>"),
         comment("t1_c", score=9, body="<p>nine</p>")],
    )
    s.close()
    app = create_app(tmp_path)
    app.config["TESTING"] = True
    return app.test_client()


def test_home_interleaves_by_rank(client):
    html = client.get("/").get_data(as_text=True)
    # NixOS #1, linux #1, NixOS #2: rank decides, not score; the empty subreddit is skipped
    assert html.index("Post t3_aaa") < html.index("Linux first") < html.index("Second")
    assert "Hot from 2 subreddits" in html
    assert 'href="/r/linux/">r/linux</a>' in html
    assert 'href="/" aria-current="page">Home' in html


def test_home_paging(client, monkeypatch):
    monkeypatch.setattr("archivvit.web.HOME_PAGE_SIZE", 2)
    first = client.get("/").get_data(as_text=True)
    assert "Second" not in first and "?page=2" in first
    second = client.get("/?page=2").get_data(as_text=True)
    assert "Second" in second and "Post t3_aaa" not in second and "← Previous" in second


def test_home_empty(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"subreddits": ["NixOS"]}))
    client = create_app(tmp_path).test_client()
    assert "Nothing archived yet" in client.get("/").get_data(as_text=True)


def test_subreddit_page(client):
    html = client.get("/r/NixOS/").get_data(as_text=True)
    assert "Post t3_aaa" in html and "Second &lt;b&gt;post&lt;/b&gt;" in html
    assert html.index("Post t3_aaa") < html.index("Second")
    assert "/r/NixOS/comments/aaa/" in html


def test_unknown_subreddit_offers_fetch_and_add(client):
    html = client.get("/r/nope/").get_data(as_text=True)
    assert "isn't one of your subreddits" in html
    assert 'name="kind" value="hot"' in html and "Add to my subreddits" in html
    assert client.get("/r/bad!name/").status_code == 404


def test_thread_page(client):
    html = client.get("/r/NixOS/comments/aaa/post/").get_data(as_text=True)
    assert "alert(1)" not in html
    assert 'href="/r/NixOS/comments/bbb/"' in html  # archived thread → local
    assert 'href="https://www.reddit.com/u/carol"' in html  # other relative links → Reddit
    # top sort: score 9 before score 5, the reply right under its parent
    assert html.index("<p>nine</p>") < html.index("<p>five</p>") < html.index("<p>reply</p>")


def test_thread_sort_old(client):
    html = client.get("/r/NixOS/comments/aaa/?sort=old").get_data(as_text=True)
    assert html.index("five") < html.index("nine")  # same created time: stable, insertion order


def test_missing_thread_offers_fetch(client):
    html = client.get("/r/NixOS/comments/zzz/some_slug/").get_data(as_text=True)
    assert "isn't in the archive" in html
    assert 'name="kind" value="thread"' in html and 'name="target" value="zzz"' in html


def test_settings_get_and_save(client, tmp_path):
    assert "Run now" not in client.get("/settings").get_data(as_text=True)  # no scheduler in tests
    r = client.post("/settings", data={
        "subreddits": "NixOS\nlinux", "posts_per_sub": "10", "scrape_interval_minutes": "30",
        "refetch_hours": "3", "hot_window_hours": "12", "max_thread_requests": "20",
        "min_delay": "2", "max_delay": "4", "retention_days": "0",
    })
    assert r.status_code == 302
    assert json.loads((tmp_path / "settings.json").read_text())["subreddits"] == ["NixOS", "linux"]
    assert "r/linux" in client.get("/settings").get_data(as_text=True)


def test_settings_errors_keep_input(client, tmp_path):
    r = client.post("/settings", data={"subreddits": "NixOS\nbad name!", "posts_per_sub": "10",
                                       "scrape_interval_minutes": "30", "refetch_hours": "3",
                                       "hot_window_hours": "12", "max_thread_requests": "20",
                                       "min_delay": "2", "max_delay": "4", "retention_days": "0"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "is not a subreddit name" in html and "bad name!" in html
    assert json.loads((tmp_path / "settings.json").read_text())["subreddits"] == ["NixOS", "linux", "empty"]


def test_renderer_linked_ids():
    assert Renderer.linked_ids('<a href="https://www.reddit.com/r/x/comments/abc/t/">', None) == ["t3_abc"]


def test_renderer_images_open_the_lightbox():
    r = Renderer(set())
    # an image link's own page would be "Not available here": the anchor is dropped, the
    # <img> becomes a lightbox anchor whose href is the image
    out = str(r('<p><a href="https://i.redd.it/a.png"><img src="https://preview.redd.it/a.png?w=640" alt="a"></a></p>'))
    assert out == ('<p><a class="md-image" href="https://preview.redd.it/a.png?w=640" target="_blank" '
                   'rel="noopener noreferrer nofollow"><img src="https://preview.redd.it/a.png?w=640" '
                   'alt="a" loading="lazy"></a></p>')
    # a bare media <img> gets the same anchor
    out = str(r('<p><img src="https://i.redd.it/b.png" alt="b"></p>'))
    assert 'class="md-image" href="https://i.redd.it/b.png"' in out and 'alt="b"' in out
    # anything else is left alone
    out = str(r('<p><a href="https://example.com/x.png"><img src="https://evil.example/x.png"></a></p>'))
    assert out == '<p><a href="https://example.com/x.png" rel="noopener noreferrer nofollow"><img src="https://evil.example/x.png"></a></p>'


def test_copy_links_are_reddit_urls(client):
    thread = client.get("/r/NixOS/comments/aaa/post/").get_data(as_text=True)
    assert 'class="copy-link" href="https://www.reddit.com/r/NixOS/comments/aaa/post/"' in thread
    home = client.get("/").get_data(as_text=True)
    assert 'class="copy-link" href="https://www.reddit.com/r/linux/comments/lll/post/"' in home


def test_keep_toggle(client):
    r = client.post("/r/NixOS/comments/aaa/keep", data={"keep": "1"})
    assert r.status_code == 302
    html = client.get("/r/NixOS/comments/aaa/").get_data(as_text=True)
    assert "Kept: never deleted" in html
    client.post("/r/NixOS/comments/aaa/keep", data={"keep": "0"})
    assert "Keep forever" in client.get("/r/NixOS/comments/aaa/").get_data(as_text=True)
    assert client.post("/r/NixOS/comments/zzz/keep", data={"keep": "1"}).status_code == 404


def test_gallery_viewer(tmp_path):
    s = Store(config.load(tmp_path).db_path)
    items = [{"url": f"https://i.redd.it/{n}.png", "src": f"https://preview.redd.it/{n}.png?width=640&s={n}",
              "srcset": None, "width": 1600, "height": 1000} for n in ("one", "two")]
    s.record_thread(post("t3_gal", post_type="gallery", url="https://www.reddit.com/gallery/gal", domain="reddit.com",
                         permalink="/r/NixOS/comments/gal/post/", gallery=items), "t3_gal", [])
    s.record_thread(post("t3_old", post_type="gallery", url="https://www.reddit.com/gallery/old", domain="reddit.com",
                         permalink="/r/NixOS/comments/old/post/"), "t3_old", [])
    s.close()
    client = create_app(tmp_path).test_client()
    html = client.get("/r/NixOS/comments/gal/post/").get_data(as_text=True)
    assert '<a class="md-image" href="https://i.redd.it/two.png"><img src="https://preview.redd.it/two.png?width=640&amp;s=two"' in html
    assert '2 / 2' in html and 'href="#g2"' in html
    # archived before galleries were parsed: still the link to Reddit
    html = client.get("/r/NixOS/comments/old/post/").get_data(as_text=True)
    assert 'class="gallery"' not in html and 'href="https://www.reddit.com/gallery/old"' in html


def test_video_post_embeds_player(tmp_path):
    s = Store(config.load(tmp_path).db_path)
    video = {"src": "https://v.redd.it/abc/HLSPlaylist.m3u8?f=hd&v=1&a=1",
             "type": "application/vnd.apple.mpegURL", "poster": "https://external-preview.redd.it/p.png"}
    s.record_thread(post("t3_vid", post_type="video", url="https://v.redd.it/abc", domain="v.redd.it",
                         permalink="/r/NixOS/comments/vid/post/", video=video), "t3_vid", [])
    # archived before video was parsed: still the link to Reddit
    s.record_thread(post("t3_old", post_type="video", url="https://v.redd.it/old", domain="v.redd.it",
                         permalink="/r/NixOS/comments/old/post/"), "t3_old", [])
    s.close()
    client = create_app(tmp_path).test_client()
    html = client.get("/r/NixOS/comments/vid/post/").get_data(as_text=True)
    assert '<video class="post-video" controls playsinline preload="metadata"' in html
    assert '<source src="https://v.redd.it/abc/HLSPlaylist.m3u8?f=hd&amp;v=1&amp;a=1"' in html
    assert 'poster="https://external-preview.redd.it/p.png"' in html
    assert 'class="link-out"' not in html
    html = client.get("/r/NixOS/comments/old/post/").get_data(as_text=True)
    assert "<video" not in html and 'class="link-out"' in html
