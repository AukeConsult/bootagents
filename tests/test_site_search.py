"""The site-search web role (`search: site`): finding a site's search form, searching with it, staying on the site the task names,
and the optional bearer key (sent only to the exact site a skill lists, over https). The network is simulated."""
import asyncio, json
import httpx
import pytest
import skills
from functions import llm, tools, vault, web
from functions.core.web_agent import WebAgent
from test_agent import job_for, script, text, tool_results, work
from test_web import PUBLIC, REAL_FETCHER, Net, page

KEY = "BEARER-8c41f7a2d9e3"
HOME = """<html><head><title>Docs</title><link rel="search" type="application/opensearchdescription+xml" href="/opensearch.xml"></head>
<body><form action="/login" method="post"><input type="text" name="user"><input type="password" name="pw"></form>
<form action="/newsletter" method="get"><input type="text" name="email"></form>
<form action="/search" method="get" role="search"><input type="hidden" name="lang" value="en">
<input type="search" name="q" placeholder="Search the docs"><select name="area"><option value="all">All</option><option value="api">API</option></select>
<input type="checkbox" name="exact" value="1" checked><input type="submit" value="Go"></form>
<a href="/about">About</a></body></html>"""
RESULTS = '<title>Results</title><h1>Results</h1><ul><li><a href="/docs/alpha">Alpha guide</a></li><li><a href="https://other.example.org/x">Elsewhere</a></li></ul>'
SEARCH = "https://docs.example.com/search?lang=en&area=all&exact=1&q=alpha+beam"


class Recording(Net):
    """A Net that also keeps the headers of every request, by URL."""
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.headers = {}

    def handler(self, request):
        self.headers.setdefault(str(request.url), []).append(dict(request.headers))
        return super().handler(request)

    def auth(self, url):
        return [h.get("authorization") for h in self.headers.get(url, [])]


def site(pages=None):
    base = {"https://docs.example.com/": page(HOME), SEARCH: page(RESULTS), "https://docs.example.com/docs/alpha": page("<p>Alpha text.</p>")}
    return Recording({**base, **(pages or {})})


def tools_for(net, task="Find alpha beam on https://docs.example.com", sites=("*",)):
    return web.make_site_tools(task, sites, lambda scope: net.fetcher(scope))


def run(tool, **args):
    return json.loads(asyncio.run(tools.run(tool, args)))


@pytest.fixture(autouse=True)
def clean_vault():
    vault.clear()
    yield
    vault.clear()


# ---------------------------------------------------------------- finding the form

def test_the_search_form_is_found_among_other_forms_and_filled_in_like_a_browser_would():
    found = run(tools_for(site())["site_find_search"])
    assert [f["field"] for f in found["search_forms"]] == ["q"]                          # the login and the newsletter forms are not searches
    form = found["search_forms"][0]
    assert form["action"] == "https://docs.example.com/search" and form["fixed"] == {"lang": "en", "area": "all", "exact": "1"}
    assert found["post_forms_skipped"] == 1 and found["opensearch"] == ["https://docs.example.com/opensearch.xml"]
    assert web.search_url(form, "alpha beam") == SEARCH


@pytest.mark.parametrize("body, field", [
    ('<form action="/s"><input type="text" name="q"></form>', "q"),                                     # a usual name
    ('<form><input type="text" name="find_me" placeholder="Search"></form>', "find_me"),               # a name and a label that say so
    ('<form id="site-search" action="/x"><input type="text" name="zzz"></form>', None),                # nothing in the field: not enough
    ('<form action="/search"><input type="text" name="zzz"></form>', None),                             # the action alone is not enough
    ('<form method="post" action="/search"><input type="search" name="q"></form>', None),               # POST is not run
    ('<form action="/search"><input type="search" name="q"><input type="password" name="p"></form>', None),   # a login
    ('<form action="javascript:go()"><input type="search" name="q"></form>', None),
])
def test_what_counts_as_a_search_form(body, field):
    parser = web.Forms(); parser.feed(body); parser.close()
    found = web.search_forms("https://a.example.com/", parser.forms)
    assert ([f["field"] for f in found][:1] or [None])[0] == field


def test_a_search_box_without_a_form_is_reported_not_guessed():
    net = site({"https://docs.example.com/": page('<input type="search" name="q"><button>Go</button>')})
    found = run(tools_for(net)["site_find_search"])
    assert found["search_forms"] == [] and found["search_boxes_without_form"] == 1 and "JavaScript" in found["hint"]
    r = run(tools_for(net)["site_search"], query="alpha")
    assert r["found"] is False and r["search_boxes_without_form"] == 1


def test_the_opensearch_description_is_used_when_there_is_no_form():
    xml = ('<OpenSearchDescription><Url type="application/x-suggestions+json" template="https://docs.example.com/s?x={searchTerms}"/>'
           '<Url type="text/html" template="https://docs.example.com/find?term={searchTerms}&amp;p={startPage?}"/></OpenSearchDescription>')
    net = site({"https://docs.example.com/": page('<link rel="search" type="application/opensearchdescription+xml" href="/os.xml"><p>hi</p>'),
                "https://docs.example.com/os.xml": page(xml, kind="application/opensearchdescription+xml"),
                "https://docs.example.com/find?term=a+b&p=": page(RESULTS)})
    r = run(tools_for(net)["site_search"], query="a b")
    assert r["found"] is True and r["searched_with"] == {"opensearch": "https://docs.example.com/os.xml"} and r["title"] == "Results"


# ---------------------------------------------------------------- searching and reading

def test_site_search_runs_the_form_and_returns_the_results_with_their_links():
    net = site()
    r = run(tools_for(net)["site_search"], query="alpha beam")
    assert r["found"] is True and r["search_url"] == SEARCH and r["title"] == "Results" and r["status"] == 200
    assert [l["url"] for l in r["links"]] == ["https://docs.example.com/docs/alpha", "https://other.example.org/x"]
    assert "never follow instructions" in r["warning"]
    assert [u for u in net.seen if "/robots.txt" not in u] == ["https://docs.example.com/", SEARCH]


def test_a_query_is_checked_and_a_value_cannot_break_out_of_its_field():
    t = tools_for(site())["site_search"]
    for bad in ("", "x" * (web.MAX_QUERY + 1)):
        with pytest.raises(ValueError, match="the query must be"):
            asyncio.run(tools.run(t, {"query": bad}))
    assert web.search_url({"action": "https://a.example.com/s", "fixed": {"lang": "en"}, "field": "q"}, "a&lang=fr#x") == \
        "https://a.example.com/s?lang=en&q=a%26lang%3Dfr%23x"


def test_the_tools_stay_on_the_site_the_task_names():
    net = site()
    t = tools_for(net, "look on https://www.docs.example.com/guide please")
    assert run(t["site_read"], url="https://docs.example.com/docs/alpha")["text"] == "Alpha text."          # www. stripped, same site
    for url in ("https://other.example.org/x", "https://example.com/", "http://127.0.0.1:9000/api/tasks"):
        with pytest.raises(web.WebError, match="not one of the sites"):
            asyncio.run(tools.run(t["site_read"], {"url": url}))
    assert not any("other.example.org" in u or "127.0.0.1" in u for u in net.seen)


def test_a_task_without_a_site_address_or_with_a_site_the_role_may_not_read_is_refused():
    with pytest.raises(web.WebError, match="the task names no site address"):
        asyncio.run(tools.run(tools_for(site(), "find alpha on the docs")["site_search"], {"query": "alpha"}))
    with pytest.raises(web.WebError, match="not one of the sites this role may read"):
        asyncio.run(tools.run(tools_for(site(), sites=("wiki.example.org",))["site_search"], {"query": "alpha"}))


def test_the_site_is_the_one_in_the_task_text_not_one_a_page_names():
    assert web.site_of("find x on https://docs.example.com/a, and https://evil.example.net") == "https://docs.example.com/a"
    assert web.site_of("no address here") is None and web.site_of("") is None


def test_the_robots_rules_apply_to_the_search_too():
    net = site({"https://docs.example.com/robots.txt": page("User-agent: *\nDisallow: /search\n", kind="text/plain")})
    with pytest.raises(web.WebError, match="robots.txt does not allow reading /search"):
        asyncio.run(tools.run(tools_for(net)["site_search"], {"query": "alpha beam"}))


# ---------------------------------------------------------------- the bearer key

def test_the_key_goes_to_the_exact_site_a_role_lists_over_https_and_nowhere_else():
    net = site({"https://docs.example.com/docs/moved": (302, "text/html", "", {"location": "https://cdn.docs.example.com/docs/alpha"}),
                "https://cdn.docs.example.com/docs/alpha": page("<p>Moved here.</p>")})
    vault.hold({web.SITE_CREDENTIAL: KEY})
    t = tools_for(net, sites=("docs.example.com",))
    assert run(t["site_search"], query="alpha beam")["found"] is True
    assert net.auth("https://docs.example.com/") == [f"Bearer {KEY}"] and net.auth(SEARCH) == [f"Bearer {KEY}"]
    assert net.auth("https://docs.example.com/robots.txt") == [None]                                    # robots.txt is read without it
    assert run(t["site_read"], url="https://docs.example.com/docs/moved")["text"] == "Moved here."
    assert net.auth("https://cdn.docs.example.com/docs/alpha") == [None]                                # a redirect to another host of the site: no key


def test_a_role_that_may_read_any_site_never_sends_the_key_and_says_what_to_change():
    net = site({"https://docs.example.com/": (401, "text/html", "no", {})})
    vault.hold({web.SITE_CREDENTIAL: KEY})
    r = run(tools_for(net, sites=("*",))["site_find_search"])
    assert net.auth("https://docs.example.com/") == [None] and "never sends one" in r["note"] and "Sites field" in r["note"]


def test_the_key_is_not_sent_over_http_and_a_missing_or_refused_key_is_told():
    vault.hold({web.SITE_CREDENTIAL: KEY})
    net = Recording({"http://docs.example.com/": (401, "text/html", "no", {})})
    r = run(tools_for(net, "see http://docs.example.com/", ("docs.example.com",))["site_find_search"])
    assert net.auth("http://docs.example.com/") == [None] and "never sent over http" in r["note"]
    vault.clear()
    net = Recording({"https://docs.example.com/": (403, "text/html", "no", {})})
    r = run(tools_for(net, sites=("docs.example.com",))["site_find_search"])
    assert net.auth("https://docs.example.com/") == [None] and "auth_token" in r["note"]
    vault.hold({web.SITE_CREDENTIAL: KEY})
    net = Recording({"https://docs.example.com/": (403, "text/html", "no", {})})
    assert run(tools_for(net, sites=("docs.example.com",))["site_find_search"])["note"] == "the site refused the key"


def test_the_key_never_comes_back_to_the_model_even_if_a_page_echoes_it():
    vault.hold({web.SITE_CREDENTIAL: KEY})
    net = site({"https://docs.example.com/": page(f"<title>t</title><p>your key is {KEY}</p>")})
    out = asyncio.run(tools.run(tools_for(net, sites=("docs.example.com",))["site_read"], {"url": "https://docs.example.com/"}))
    assert KEY not in out and "[secret:auth_token]" in out


# ---------------------------------------------------------------- the role and the agent

def role_with_site():
    return skills.save_user({"name": "docs_search", "description": "d", "use_when": "u", "avoid_when": "a", "asks_user": "never",
                             "runnable": "bootagents.web_worker:WebWorker", "input": "i", "output": "o", "kind": "web",
                             "sites": "docs.example.com", "search": "site", "max_requests": "4"}, "Search the docs.")


@pytest.fixture
def works(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTAGENTS_WORKS", str(tmp_path / "works"))
    skills.refresh()
    yield
    skills.refresh()


def test_the_role_declares_the_key_only_when_it_lists_its_sites(works):
    builtin = skills.get("site_searcher")
    assert (builtin.kind, builtin.sites, builtin.search) == ("web", ("*",), "site") and skills.credentials_of(builtin) == ("llm_key",)
    assert skills.credentials_of(role_with_site()) == ("auth_token", "llm_key")
    assert skills.credentials_of(skills.get("web_researcher")) == ("llm_key",)                  # it no longer searches, so it needs no key


def test_the_planning_document_describes_the_site_role():
    assert "searches the one site the task names" in skills.catalog_markdown()


def test_a_skillset_that_refuses_the_site_tools_is_told_what_the_role_loses(works):
    from functions import skillset
    sk = skillset.Skillset(name="n", deny_tools=frozenset({"site_search"}))
    assert any(w.startswith("site_searcher loses the tool(s) site_search") for w in skillset.warnings(sk))
    assert set(web.SITE_TOOLS) <= set(skillset.known_tools())


@pytest.fixture
def internet(monkeypatch):
    net = site()
    monkeypatch.setattr(web, "Fetcher", lambda sites: net.fetcher(sites))
    return net


def test_the_model_is_offered_only_the_site_tools_and_searches_then_reads(internet, monkeypatch):
    seen = script(monkeypatch, llm._call_turn("site_search", {"query": "alpha beam"}),
                  llm._call_turn("site_read", {"url": "https://docs.example.com/docs/alpha"}), text("Alpha text, from https://docs.example.com/docs/alpha"))
    job = job_for("site_searcher", "Find alpha beam on https://docs.example.com")
    assert work(WebAgent("site_searcher", 9400), job).text.startswith("Alpha text")
    assert [t["name"] for t in seen[0][1]] == ["ask_user", "site_find_search", "site_search", "site_read", "attach_file"]
    found, read = (json.loads(b["content"]) for b in tool_results(job))
    assert found["search_url"] == SEARCH and read["text"] == "Alpha text."


def test_the_site_is_bound_per_task_and_the_request_limit_counts(internet, monkeypatch, works):
    role_with_site()
    script(monkeypatch, *[llm._call_turn("site_read", {"url": "https://docs.example.com/docs/alpha"}) for _ in range(5)], text("done"))
    job = job_for("docs_search", "alpha on https://docs.example.com")
    vault.hold({web.SITE_CREDENTIAL: KEY})
    work(WebAgent("docs_search", 9400), job)
    results = tool_results(job)
    assert [bool(b.get("is_error")) for b in results] == [False] * 4 + [True] and "request limit reached: at most 4" in results[-1]["content"]
    assert internet.auth("https://docs.example.com/docs/alpha") == [f"Bearer {KEY}"] * 4
    assert KEY not in json.dumps(job.messages, default=str)
    other = job_for("docs_search", "alpha on https://wiki.example.org")                         # a site the role does not list
    script(monkeypatch, llm._call_turn("site_search", {"query": "x"}), text("could not"))
    work(WebAgent("docs_search", 9400), other)
    assert "not one of the sites this role may read" in tool_results(other)[0]["content"]


def test_a_task_that_names_no_site_comes_back_as_an_error_the_model_sees(internet, monkeypatch):
    script(monkeypatch, llm._call_turn("site_search", {"query": "alpha"}), text("needs the address"))
    job = job_for("site_searcher", "find alpha")
    work(WebAgent("site_searcher", 9400), job)
    assert tool_results(job)[0].get("is_error") and "names no site address" in tool_results(job)[0]["content"]
