import re

from conftest import MANAGER, PASSWORD
from test_roles import visits


def test_every_post_needs_a_token(app, log_in):
    maria = log_in(MANAGER)
    app.config["WTF_CSRF_ENABLED"] = True
    posts = [(endpoint, path) for endpoint, method, path in visits(app, set()) if method == "POST"]
    assert len(posts) >= 7
    for endpoint, path in posts:
        reply = maria.post(path)
        assert reply.status_code == 400 and "CSRF" in reply.text, endpoint


def test_the_login_form_includes_the_token(app, client):
    app.config["WTF_CSRF_ENABLED"] = True
    token = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/login").text).group(1)
    reply = client.post("/login", data={"csrf_token": token, "email": MANAGER, "password": PASSWORD})
    assert reply.location == "/"
