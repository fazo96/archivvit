import gzip
from pathlib import Path

from archivvit import parse

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return gzip.open(FIXTURES / f"{name}.html.gz").read().decode()


def test_hot_first_page():
    listing = parse.parse_listing(load("hot"))
    assert len(listing.posts) == 3
    assert all(p.id.startswith("t3_") for p in listing.posts)
    assert all(p.subreddit == "NixOS" and p.title and p.permalink.startswith("/r/NixOS/comments/") for p in listing.posts)
    assert listing.next_url and "/svc/shreddit/community-more-posts/hot/" in listing.next_url
    assert "&amp;" not in listing.next_url


def test_more_posts_partial_skips_ads():
    listing = parse.parse_listing(load("more_posts"))
    assert len(listing.posts) == 24
    assert len({p.id for p in listing.posts}) == 24
    assert listing.next_url
    p = listing.posts[0]
    assert p.score is not None and p.comment_count is not None and p.created


def test_thread():
    frag = parse.parse_comments(load("thread"))
    assert frag.post and frag.post.id == "t3_1xcf0jh"
    assert frag.post.body_html
    assert len(frag.comments) == 24
    ids = {c.id for c in frag.comments}
    assert all(c.post_id == "t3_1xcf0jh" for c in frag.comments)
    top = [c for c in frag.comments if c.depth == 0]
    assert top and all(c.parent_id is None for c in top)
    replies = [c for c in frag.comments if c.depth > 0]
    assert replies and all(c.parent_id in ids for c in replies)
    assert all(c.body_html for c in frag.comments if c.author != "[deleted]")
    assert frag.more and all(m.cursor and "/svc/shreddit/more-comments/" in m.url for m in frag.more)


def test_thread_comments_outside_first_html_root():
    # Reddit streams the comment tree in <template> blocks after </html>; libxml2 leaves them
    # outside the first root, which is why parse.py queries the whole tree.
    import lxml.html

    doc = lxml.html.document_fromstring(load("thread"))
    assert doc.cssselect("shreddit-comment") == []
    assert len(parse.parse_comments(load("thread")).comments) == 24


def test_comment_body_is_own_not_childs():
    frag = parse.parse_comments(load("thread"))
    by_id = {c.id: c for c in frag.comments}
    child = next(c for c in frag.comments if c.parent_id)
    assert by_id[child.parent_id].body_html != child.body_html


def test_more_comments_response():
    frag = parse.parse_comments(load("more_comments"))
    assert frag.post is None
    assert len(frag.comments) == 2
    assert all(c.parent_id for c in frag.comments)


def test_continue_thread_page():
    frag = parse.parse_comments(load("continue_thread"))
    assert len(frag.comments) == 4


def test_challenge_detection():
    assert not parse.is_challenge(load("hot"))
    page = '<html><script>e.elements.namedItem("solution").value=n</script><form></form></html>'
    assert parse.is_challenge(page)


# The markup of a real gallery post's thread page, trimmed: the first slide's preview is loaded
# (src/srcset), later ones are lazy (data-lazy-*); the full image sits in Reddit's lightbox.
GALLERY = """<html><body>
<shreddit-post id="t3_gal" view-context="CommentsPage" post-type="gallery" subreddit-name="linux_gaming"
  post-title="A gallery" permalink="/r/linux_gaming/comments/gal/a_gallery/" content-href="https://www.reddit.com/gallery/gal"
  domain="reddit.com">
<gallery-carousel post-id="t3_gal"><ul>
  <li slot="page-1">
    <img class="post-background-image-filter" src="https://preview.redd.it/a-v0-one.png?width=640&amp;s=bg">
    <figure>
      <img class="non-lightboxed-content" src="https://preview.redd.it/a-v0-one.png?width=640&amp;s=1"
        srcset="https://preview.redd.it/a-v0-one.png?width=320&amp;s=0 320w, https://preview.redd.it/a-v0-one.png?width=640&amp;s=1 640w"
        width="1600" height="1000">
      <div class="lightboxed-content hidden"><zoomable-img><img src="https://i.redd.it/one.png"></zoomable-img></div>
    </figure>
  </li>
  <li slot="page-2">
    <figure>
      <img data-lazy-src="https://preview.redd.it/a-v0-two.png?width=640&amp;s=2"
        data-lazy-srcset="https://preview.redd.it/a-v0-two.png?width=640&amp;s=2 640w" width="800" height="1200">
      <div class="lightboxed-content hidden"><zoomable-img><img src="https://i.redd.it/two.png"></zoomable-img></div>
    </figure>
  </li>
  <li slot="page-3"><figure><img src="javascript:alert(1)"></figure></li>
</ul></gallery-carousel>
</shreddit-post>
</body></html>"""


def test_gallery():
    post = parse.parse_comments(GALLERY).post
    assert post.gallery == [
        {"url": "https://i.redd.it/one.png", "src": "https://preview.redd.it/a-v0-one.png?width=640&s=1",
         "srcset": "https://preview.redd.it/a-v0-one.png?width=320&s=0 320w, "
                   "https://preview.redd.it/a-v0-one.png?width=640&s=1 640w",
         "width": 1600, "height": 1000},
        {"url": "https://i.redd.it/two.png", "src": "https://preview.redd.it/a-v0-two.png?width=640&s=2",
         "srcset": "https://preview.redd.it/a-v0-two.png?width=640&s=2 640w", "width": 800, "height": 1200},
    ]
    assert parse.parse_comments(load("thread")).post.gallery is None

# A video post's thread page, trimmed to the post: the player holds Reddit's HLS playlist and the
# poster image shown before it plays. The second post is an ad in a feed, not the thread's post.
VIDEO = """<html><body>
<shreddit-post id="t3_vid" view-context="CommentsPage" post-type="video" subreddit-name="linux"
  post-title="A video" permalink="/r/linux/comments/vid/a_video/" content-href="https://v.redd.it/abc"
  domain="v.redd.it">
<shreddit-async-loader bundlename="shreddit_player_loader">
  <shreddit-player src="https://v.redd.it/abc/HLSPlaylist.m3u8?f=hd&amp;v=1&amp;a=1" autoplay="" post-id="t3_vid">
    <source src="https://v.redd.it/abc/HLSPlaylist.m3u8?f=hd&amp;v=1&amp;a=1"
      type="application/vnd.apple.mpegURL">
    <img alt="media poster" src="https://external-preview.redd.it/poster.png?width=640&amp;s=x">
  </shreddit-player>
</shreddit-async-loader>
</shreddit-post>
<shreddit-post id="t3_ad" post-type="video" subreddit-name="linux">
  <shreddit-player src="https://v.redd.it/ad/HLSPlaylist.m3u8"></shreddit-player>
</shreddit-post>
</body></html>"""


def test_video():
    post = parse.parse_comments(VIDEO).post
    assert post.video == {
        "src": "https://v.redd.it/abc/HLSPlaylist.m3u8?f=hd&v=1&a=1",
        "type": "application/vnd.apple.mpegURL",
        "poster": "https://external-preview.redd.it/poster.png?width=640&s=x",
    }
    # no post of its own in the page: nothing to embed, and not the other post's player
    assert parse.parse_comments(VIDEO.replace('view-context="CommentsPage"', 'view-context="SubredditFeed"')).post is None
    assert parse.parse_comments(load("thread")).post.video is None
