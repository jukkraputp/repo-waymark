"""Retrieval benchmark data: a wiki for psf/requests, questions with their answers, and prompts that must
stay silent. DEV was used to tune scripts/mapsearch.py; TEST was scored once, after tuning. Keep it that
way: tune on DEV and report TEST. See benchmarks/retrieval.py."""
WIKI = {
"redirects": ("Redirects", "How redirects are followed.", "redirect, 302", """
sessions.py SessionRedirectMixin.resolve_redirects — loop that follows 3xx responses and builds each next request
sessions.py SessionRedirectMixin.get_redirect_target — reads and decodes the Location header
sessions.py SessionRedirectMixin.should_strip_auth — decides whether Authorization survives a host, port or scheme change
sessions.py SessionRedirectMixin.rebuild_auth — drops credentials on redirect and reapplies netrc
sessions.py SessionRedirectMixin.rebuild_method — turns POST into GET after 301, 302 and 303
sessions.py SessionRedirectMixin.rebuild_proxies — re-evaluates proxies and Proxy-Authorization for the new URL
utils.py rewind_body — seeks a streamed body back so it can be resent
exceptions.py TooManyRedirects — raised after max_redirects
"""),
"sessions": ("Sessions", "Session state, defaults and dispatch.", "session", """
sessions.py merge_setting — precedence of per-request over session values; None removes a key
sessions.py Session.send — sends a prepared request, runs hooks, stores cookies, follows redirects
sessions.py Session.prepare_request — merges session headers, params, auth and cookies into one request
sessions.py Session.merge_environment_settings — applies trust_env: proxies, REQUESTS_CA_BUNDLE, verify, cert
sessions.py Session.mount — registers a transport adapter for a URL prefix, longest prefix first
sessions.py Session.get_adapter — picks the adapter; raises InvalidSchema when none matches
sessions.py Session.__getstate__ — which attributes survive pickling
utils.py default_headers — User-Agent, Accept-Encoding and Accept sent by default
"""),
"transport": ("Transport", "HTTPAdapter and urllib3.", "adapter, urllib3", """
adapters.py HTTPAdapter.send — calls urllib3 urlopen and maps its errors to requests exceptions; builds the connect and read timeout
adapters.py HTTPAdapter.init_poolmanager — pool_connections, pool_maxsize and block
adapters.py HTTPAdapter.__init__ — max_retries becomes a urllib3 Retry; default is no retries
adapters.py HTTPAdapter.cert_verify — CA bundle path, client certificate and key checks
adapters.py HTTPAdapter.get_connection_with_tls_context — picks the pool for the URL, proxy and TLS settings
adapters.py HTTPAdapter.request_url — absolute URL for plain HTTP proxies, path only otherwise
adapters.py HTTPAdapter.build_response — wraps the urllib3 response in a Response
Trap: adapters.py HTTPAdapter.get_connection — deprecated, ignores TLS settings; use get_connection_with_tls_context
certs.py — returns the certifi bundle location
"""),
"proxies": ("Proxies", "Choosing and bypassing proxies.", "proxy", """
utils.py should_bypass_proxies — NO_PROXY matching for hosts, IPs and CIDR ranges
utils.py select_proxy — scheme and host lookup order in the proxies dict
utils.py resolve_proxies — merges environment proxies into the request's own
utils.py get_environ_proxies — reads HTTP_PROXY and HTTPS_PROXY
adapters.py HTTPAdapter.proxy_manager_for — one cached manager per proxy, including SOCKS
adapters.py HTTPAdapter.proxy_headers — sends Proxy-Authorization from the proxy URL's user info
utils.py prepend_scheme_if_needed — accepts proxy URLs without a scheme
"""),
"request-bodies": ("Request bodies", "Encoding data, json and files.", "body, payload, upload", """
models.py PreparedRequest.prepare_body — chooses json, form, multipart or streamed body and the Content-Type
models.py RequestEncodingMixin._encode_files — builds multipart uploads: filename, content type, extra headers
models.py RequestEncodingMixin._encode_params — form-encodes dicts and lists of tuples
models.py PreparedRequest.prepare_content_length — sets Content-Length, also for an empty POST
utils.py super_len — size of files, streams and strings; decides chunked encoding
utils.py guess_filename — takes the upload name from the file object
"""),
"urls-headers": ("URLs and headers", "Preparing and validating.", "url, header", """
models.py PreparedRequest.prepare_url — parses, IDNA-encodes and requotes; raises MissingSchema and InvalidURL
utils.py requote_uri — percent-encoding of already quoted URLs
models.py RequestEncodingMixin.path_url — request path and query string
models.py PreparedRequest.prepare_headers — copies headers into a case-insensitive dict
utils.py check_header_validity — rejects newlines, leading whitespace and non-string header values
structures.py CaseInsensitiveDict — header mapping that ignores case but keeps the original spelling
"""),
"responses": ("Responses", "Reading and decoding responses.", "response", """
models.py Response.json — detects UTF-8/16/32 and raises JSONDecodeError
models.py Response.text — decodes content with encoding, else apparent_encoding
models.py Response.apparent_encoding — charset guess from chardet or charset_normalizer
utils.py get_encoding_from_headers — charset from Content-Type; ISO-8859-1 default for text
models.py Response.iter_content — streams the body in chunks; raises ChunkedEncodingError and StreamConsumedError
models.py Response.iter_lines — splits a stream into lines; delimiter handling
models.py Response.raise_for_status — HTTPError message for 4xx and 5xx
models.py Response.links — parsed Link header for pagination
models.py Response.close — releases the connection to the pool
sessions.py Session.send — sets elapsed and history
"""),
"cookies": ("Cookies", "Cookie jar and matching.", "cookie", """
cookies.py RequestsCookieJar — dict-like jar; get, set and update
cookies.py RequestsCookieJar._find_no_duplicates — raises CookieConflictError when two domains share a name
cookies.py extract_cookies_to_jar — stores Set-Cookie from a response
cookies.py get_cookie_header — builds the Cookie header for a request
cookies.py create_cookie — builds a cookie with domain, path, expires and secure
cookies.py merge_cookies — combines session and request cookies
models.py PreparedRequest.prepare_cookies — only takes effect once per prepared request
"""),
"auth": ("Authentication", "Basic, digest and netrc.", "auth, login, credentials", """
auth.py HTTPDigestAuth.handle_401 — answers the digest challenge and resends
auth.py HTTPDigestAuth.build_digest_header — nonce count, qop and the MD5 or SHA algorithm
auth.py _basic_auth_str — encodes user and password as latin1
utils.py get_netrc_auth — looks up the host in .netrc
utils.py get_auth_from_url — user and password embedded in the URL
models.py PreparedRequest.prepare_auth — applies auth and recomputes Content-Length
"""),
"errors": ("Exceptions", "Exception hierarchy.", "exception, error", """
exceptions.py RequestException — base class; carries request and response
exceptions.py ConnectTimeout — is both a ConnectionError and a Timeout, safe to retry
exceptions.py JSONDecodeError — subclasses both requests and json errors; pickling support
status_codes.py — names such as codes.ok and codes.teapot
hooks.py dispatch_hook — runs response hooks and replaces the response
"""),
"packaging": ("Compatibility", "Dependencies and environment.", "dependency, version", """
__init__.py check_compatibility — supported urllib3 and chardet versions; emits RequestsDependencyWarning
compat.py _resolve_char_detection — picks chardet or charset_normalizer
help.py info — bug report details printed by python -m requests.help
packages.py — keeps requests.packages.urllib3 importable
"""),
}
# (question, [acceptable "file symbol-last-segment"])
DEV = [
("why does my Authorization header disappear when the server redirects to another domain?", ["sessions.py should_strip_auth","sessions.py rebuild_auth"]),
("POST becomes GET after a 302, where is that decided", ["sessions.py rebuild_method"]),
("where do we turn urllib3 errors into our own exceptions", ["adapters.py send"]),
("NO_PROXY with a CIDR range is ignored, find out why", ["utils.py should_bypass_proxies"]),
("change the connection pool size default", ["adapters.py init_poolmanager"]),
("multipart upload sends the wrong filename for my file object", ["models.py _encode_files","utils.py guess_filename"]),
("response text shows garbled characters because the charset is wrong", ["models.py text","models.py apparent_encoding","utils.py get_encoding_from_headers"]),
("requests raises a cookie conflict when two domains set the same cookie name", ["cookies.py _find_no_duplicates"]),
("digest authentication with SHA-256 fails", ["auth.py build_digest_header","auth.py handle_401"]),
("netrc credentials are used even though I passed none", ["utils.py get_netrc_auth"]),
("session headers set to None should be removed from the request", ["sessions.py merge_setting"]),
("header value with a newline should be rejected", ["utils.py check_header_validity"]),
("pickling a session loses my adapter settings", ["sessions.py __getstate__"]),
("what does the default user agent look like and where is it set", ["utils.py default_headers"]),
("retry policy: how is max_retries passed down", ["adapters.py __init__"]),
("streaming download stops with ChunkedEncodingError", ["models.py iter_content"]),
("raise_for_status message should include the reason", ["models.py raise_for_status"]),
("REQUESTS_CA_BUNDLE is not picked up", ["sessions.py merge_environment_settings"]),
("client certificate and private key path validation", ["adapters.py cert_verify"]),
("หา code ที่ set Content-Length ตอน POST body ว่าง", ["models.py prepare_content_length"]),
("ช่วยดูว่า proxy แบบ SOCKS สร้าง manager ตรงไหน", ["adapters.py proxy_manager_for"]),
("the dependency warning about chardet versions is wrong", ["__init__.py check_compatibility"]),
("add a helper to follow the pagination Link header", ["models.py links"]),
("international domain names fail with InvalidURL", ["models.py prepare_url"]),
]
TEST = [
("infinite redirect loop should stop after a limit", ["exceptions.py TooManyRedirects","sessions.py resolve_redirects"]),
("body is empty when a streamed upload gets redirected", ["utils.py rewind_body"]),
("Location header with non-ascii characters is decoded incorrectly", ["sessions.py get_redirect_target"]),
("how does it choose which transport adapter to use for a url prefix", ["sessions.py get_adapter","sessions.py mount"]),
("no connection adapters were found error", ["sessions.py get_adapter"]),
("proxy password is not sent to the proxy", ["adapters.py proxy_headers","sessions.py rebuild_proxies"]),
("HTTPS_PROXY environment variable handling", ["utils.py get_environ_proxies","utils.py resolve_proxies"]),
("json response with a UTF-16 body fails to parse", ["models.py json"]),
("iterating lines of a stream breaks when the delimiter is split across chunks", ["models.py iter_lines"]),
("connections are never returned to the pool", ["models.py close"]),
("set a cookie with an expiry date and path", ["cookies.py create_cookie"]),
("Set-Cookie from the response isn't stored in the jar", ["cookies.py extract_cookies_to_jar"]),
("username and password in the url are ignored", ["utils.py get_auth_from_url"]),
("basic auth with unicode password", ["auth.py _basic_auth_str"]),
("form data given as list of tuples loses duplicates", ["models.py _encode_params"]),
("double percent-encoding of an already quoted url", ["utils.py requote_uri"]),
("is it safe to retry after a connect timeout", ["exceptions.py ConnectTimeout"]),
("response hook that returns a new response is ignored", ["hooks.py dispatch_hook"]),
("header lookup should ignore case", ["structures.py CaseInsensitiveDict"]),
("file size detection for chunked uploads", ["utils.py super_len"]),
("timeout tuple for connect and read, where is it built", ["adapters.py send"]),
("where does certifi's bundle path come from", ["certs.py certs","adapters.py cert_verify"]),
("แก้ให้ json body ใส่ Content-Type ถูกต้อง", ["models.py prepare_body"]),
("elapsed time of a response is wrong, หาให้หน่อย", ["sessions.py send"]),
]
NEG_DEV = ["write a commit message for the staged changes","run the tests and tell me what fails","rename this variable to something clearer",
"explain what a race condition is","thanks, that looks good","open a pull request against main","bump the version to 3.0","สรุปที่ทำไปวันนี้ให้หน่อย",
"make the README shorter","ทำต่อเลย","what time is it in Bangkok","delete the old screenshots folder","set up a GitHub action for linting","why is CI slow","format the code with ruff"]
NEG_TEST = ["yes, go ahead","can you add type hints to the tests folder","convert this markdown table to csv","what changed since last week","squash the last three commits",
"ช่วยเขียน release note","undo that","create a new branch for this","is there a simpler way to write this function","add a docstring to every public method","ลบไฟล์ที่ไม่ใช้",
"which files are the largest","translate the docs into Thai","write a blog post about the release","sort the imports"]
NEG_DEV += ["close the issue when you are done","send me a summary by email","give me more info about that","merge it","get the latest changes from main","copy the text into the changelog","prepare the slides for Monday","mount the docker volume","what does the json file contain","link the two documents","check the headers of the table","use a hook to run this on save","sign in to the dashboard and take a screenshot","write the session notes","is the cookie banner done","the request from the customer is urgent","respond to the review comments","close all tabs","follow the style guide","ship the next version"]
NEG_TEST += ["close the window","text me when it lands","add the info panel to the settings page","which dashboard has the error chart","mute the notifications","post the announcement on Monday","make the header sticky on scroll","the login page needs a new logo","split the invoice into two payments","rename the cookie policy page"]
NEG_DEV += ["merge the pull request", "reply to the merge request", "ช่วย merge pull request นี้ให้ด้วย", "แปลข่าวหน่อย"]
