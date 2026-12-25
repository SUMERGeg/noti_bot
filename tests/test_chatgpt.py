import base64
import hashlib
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from app.chatgpt import CLIENT, REDIRECT
from app.main import create_app
from test_app import signed


def test_plugin(tmp_path):
    url = "https://example.com"
    app = create_app(database_url=f"sqlite:///{tmp_path/'plugin.db'}", bot_token="test-token",
                     dev_mode=False, public_url=url)
    with TestClient(app, base_url=url, follow_redirects=False) as c:
        def rpc(method, params=None, bearer=""):
            return c.post("/mcp", headers={"Authorization":"Bearer "+bearer},
                          json={"jsonrpc":"2.0","id":1,"method":method,"params":params or {}})

        info = rpc("initialize").json()["result"]
        assert info["capabilities"] == {"tools":{}}
        tools = rpc("tools/list").json()["result"]["tools"]
        assert {tool["name"] for tool in tools} == {"save_cbt", "save_smer", "start_interview"}
        for tool in tools:
            assert tool["name"] in info["instructions"]
            if tool["name"] == "start_interview":
                assert tool["annotations"]["readOnlyHint"]
                continue
            fields = tool["inputSchema"]["properties"]
            if "stages" in fields:
                fields = fields["stages"]["items"]["properties"]
            assert all(key in tool["description"] for key in fields if key != "day")
        for diary, field in [("cbt","impulse"), ("smer","evidence_against")]:
            guide = rpc("tools/call", {"name":"start_interview","arguments":{"diary":diary}})
            text = guide.json()["result"]["content"][0]["text"]
            assert field in text and "save_"+diary in text
            assert "всю ситуацию" in text and "черновик в таблице" in text
            assert "Если данных достаточно" in text and "После подтверждения" in text
        call = {"name":"save_cbt","arguments":{"day":"2026-12-25","before":0,"situation":"Тест"}}
        assert rpc("tools/call",call).json()["result"]["_meta"]["mcp/www_authenticate"]
        assert c.post("/api/chatgpt?zone=UTC").status_code == 401
        pin = c.post("/api/chatgpt?zone=UTC",headers=signed()).json()["code"]
        verifier = "A"*50
        proof = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params = dict(client_id=CLIENT,redirect_uri=REDIRECT,resource=url+"/mcp",
                      code_challenge=proof,code_challenge_method="S256",response_type="code",state="abc")
        assert c.get("/authorize",params={**params,"redirect_uri":"https://example.org"}).status_code==400
        page = c.get("/authorize", params=params)
        assert page.headers["referrer-policy"] == "same-origin"
        for origin in ["null", "https://example.org"]:
            rejected = c.post("/authorize", params=params, data={"pin":pin}, headers={"Origin":origin})
            assert rejected.status_code == 403
        def approve():
            return c.post("/authorize",params=params,data={"pin":pin},headers={"Origin":url})
        response = approve()
        assert response.status_code == 303
        assert approve().status_code != 303
        q = parse_qs(urlparse(response.headers["location"]).query)
        assert q["state"]==["abc"] and q["iss"]==[url]
        grant = dict(client_id=CLIENT,redirect_uri=REDIRECT,grant_type="authorization_code",
                     code=q["code"][0],code_verifier=verifier)
        assert c.post("/token",data={**grant,"code_verifier":"B"*50}).status_code==400
        tokens = c.post("/token",data=grant).json()
        assert c.post("/token",data=grant).status_code==400
        assert not rpc("tools/call",call,tokens["access_token"]).json()["result"]["isError"]
        refresh = dict(client_id=CLIENT,grant_type="refresh_token",refresh_token=tokens["refresh_token"])
        key = c.post("/token",data=refresh).json()["access_token"]
        assert rpc("tools/call",call,tokens["access_token"]).json()["result"]["isError"]
        call = {"name":"save_smer","arguments":{"day":"2026-12-25","stages":[{"thoughts":"Тест"}]}}
        assert not rpc("tools/call",call,key).json()["result"]["isError"]
        path = "/api/therapy?start=2026-12-21"
        assert [x["content"]["kind"] for x in c.get(path,headers=signed()).json()]==["cbt","smer"]
        assert c.get(path,headers=signed(99)).json()==[]
        assert c.delete("/api/chatgpt",headers=signed()).status_code==204
        assert rpc("tools/call",call,key).json()["result"]["isError"]
        assert len(c.get(path,headers=signed()).json())==2
