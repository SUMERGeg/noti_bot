"""Write-only ChatGPT connection for the two therapy diaries."""
import base64
import hashlib
import re
import secrets
import time
from datetime import date, datetime
from urllib.parse import parse_qs, urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import BigInteger, delete, select
from sqlalchemy.orm import Mapped, mapped_column

from app.store import Base
from app.therapy import CBT, SMER, TherapyEntry

CLIENT = "https://chatgpt.com/oauth/client.json"
REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"
SCOPE = "therapy.write"
NO_CACHE = {"Cache-Control": "no-store"}
METHOD = "S256"
INTERVIEWS = {
    "cbt": [
        ("situation", "Что произошло перед тем, как возникло желание выполнить компульсию?"),
        ("obsession", "Какая мысль появилась и чего ты испугалась?"),
        ("before", "Какой была тревога в начале по шкале от 0 до 100?"),
        ("impulse", "Что захотелось сделать или избежать? Что из этого ты сделала?"),
        ("thought", "Была ли мысль, которая помогла посмотреть на ситуацию со стороны?"),
        ("behavior", "Как ты в итоге поступила в ответ на этот импульс?"),
        ("outcome", "Чем всё закончилось? Что ты заметила?"),
        ("after", "Если прошло 15–20 минут, какой стала тревога от 0 до 100?"),
    ],
    "smer": [
        ("situation", "Какую ситуацию хочется разобрать?"),
        ("thoughts", "Какие мысли тогда появились?"),
        ("emotions", "Какие эмоции ты почувствовала?"),
        ("reaction", "Как отреагировало тело и что ты сделала?"),
        ("evidence_for", "Что говорит в пользу этой мысли?"),
        ("evidence_against", "Какие факты говорят против неё?"),
    ],
}

INSTRUCTIONS = (
    "На «хочу записать компульсию» вызови start_interview с diary=cbt, на «хочу записать СМЭР» "
    "с diary=smer. Также запускай опрос при просьбе пройти по пунктам. Задавай по одному вопросу, "
    "учти уже сказанное. После опроса покажи черновик и дождись подтверждения перед записью. "
    "Если пользователь сразу диктует готовую запись и просит сохранить без опроса, разбери её по шаблону. "
    "КПТ — save_cbt, СМЭР — save_smer. Следуй названному дневнику. Если он не указан, "
    "выбирай КПТ для обсессий и компульсий, СМЭР для разбора мыслей, эмоций и реакций. "
    "Если выбор неоднозначен, спроси только «КПТ или СМЭР?». "
    "Пиши от первого лица, сохраняй смысл и слова пользователя. Не додумывай оценки, "
    "реакции, аргументы и выводы. При прямом сохранении пропускай неизвестные поля. "
    "Не сохраняй обсуждение, пример или черновик без просьбы. Не переноси в запись посторонние "
    "сведения из чата. Для сегодняшней записи пропусти day. Если дата неоднозначна, уточни её. "
    "После успешного вызова коротко подтверди дневник и дату. При ошибке не сообщай об успехе."
)


class Connection(Base):
    __tablename__ = "therapy_connections"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    zone: Mapped[str]
    pending: Mapped[str | None] = mapped_column(unique=True)
    deadline: Mapped[int]
    challenge: Mapped[str | None]
    access: Mapped[str | None] = mapped_column(unique=True)
    expires: Mapped[int] = mapped_column(default=0)
    refresh: Mapped[str | None] = mapped_column(unique=True)
    refresh_until: Mapped[int] = mapped_column(default=0)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def tools():
    public = [{"type":"noauth"}]
    yield dict(name="start_interview", title="Начать пошаговую запись",
               description="Запросить вопросы по пунктам для «хочу записать компульсию» (cbt), "
                           "«хочу записать КПТ» (cbt) или «хочу записать СМЭР» (smer). "
                           "Возвращает только шаблон, без сохранения и чтения дневника.",
               inputSchema={"type":"object", "properties":{"diary":{"type":"string","enum":["cbt","smer"]}},
                            "required":["diary"], "additionalProperties":False},
               securitySchemes=public, _meta={"securitySchemes":public},
               annotations=dict(readOnlyHint=True, destructiveHint=False,
                                openWorldHint=False, idempotentHint=True))
    for model, name, title, description in [
        (CBT, "save_cbt", "Записать в дневник КПТ",
         "Один эпизод на запись. Шаблон КПТ по порядку. "
         "1. situation — ситуация и триггер. 2. obsession — навязчивая мысль и страх, "
         "before — начальная тревога SUDS 0–100. 3. impulse — импульс, компульсия или избегание, "
         "различай желание и совершённое действие. 4. thought — своя функциональная мысль, "
         "позиция наблюдателя или сомнение в сомнении. 5. behavior — фактический ответ по ERP. "
         "6. outcome — итог и переоценка, after — SUDS через 15–20 минут. Не подставляй ноль вместо пропуска."),
        (SMER, "save_smer", "Записать в дневник СМЭР",
         "Одна ситуация за вызов. stages — один этап или цепочка по порядку, если реакция "
         "стала новым триггером. Не создавай второе звено автоматически. "
         "На каждом этапе stage — название, situation — событие, thoughts — мысли и указанная "
         "уверенность в них, emotions — чувства и их интенсивность, reaction — ощущения тела и действия, "
         "evidence_for и evidence_against — аргументы за и против именно этой мысли. "
         "Сохраняй несколько аргументов отдельными строками.")
    ]:
        schema = model.model_json_schema()
        schema["properties"].pop("kind")
        schema["required"].remove("kind")
        schema["properties"]["day"] = {"type": "string", "format": "date",
                                       "description": "YYYY-MM-DD. Для сегодняшней записи пропусти."}
        if model is SMER:
            schema["properties"]["stages"]["items"] = schema.pop("$defs")["Stage"]
        security = [{"type": "oauth2", "scopes": [SCOPE]}]
        yield dict(name=name, title=title, inputSchema=schema,
                   description=title + ". После опроса только по подтверждению, иначе по прямой просьбе сохранить. Разбери рассказ от первого лица, "
                   "сохрани формулировки, не придумывай факты, оценки или советы. Пропускай неизвестные поля. "
                   "Не дублируй запись. " + description,
                   securitySchemes=security, _meta={"securitySchemes": security},
                   annotations=dict(readOnlyHint=False, destructiveHint=False,
                                    openWorldHint=False, idempotentHint=False))


def chatgpt_router(sessions, user, url, owner):
    router = APIRouter()
    issuer = url.rstrip("/")
    resource = issuer + "/mcp"
    metadata = issuer + "/.well-known/oauth-protected-resource/mcp"
    challenge = f'Bearer resource_metadata="{metadata}", scope="{SCOPE}"'
    catalog = list(tools())

    @router.post("/api/chatgpt")
    def pair(zone: str, uid: int = Depends(user)):
        try:
            ZoneInfo(zone)
        except (ValueError, ZoneInfoNotFoundError):
            raise HTTPException(422, "Неизвестный часовой пояс")
        pin = secrets.token_hex(8)
        with sessions.begin() as db:
            row = db.get(Connection, uid, with_for_update=True)
            if not row:
                row = Connection(user_id=uid)
                db.add(row)
            row.zone = zone
            row.pending = digest(pin)
            row.deadline = int(time.time()) + 600
            row.challenge = None
        return JSONResponse({"code": pin, "url": resource}, headers=NO_CACHE)

    @router.delete("/api/chatgpt", status_code=204)
    def disconnect(uid: int = Depends(user)):
        with sessions.begin() as db:
            db.execute(delete(Connection).where(Connection.user_id == uid))
        return Response(status_code=204)

    @router.get("/.well-known/oauth-protected-resource")
    @router.get("/.well-known/oauth-protected-resource/mcp")
    def protected_resource():
        return dict(resource=resource, authorization_servers=[issuer], scopes_supported=[SCOPE],
                    bearer_methods_supported=["header"])

    @router.get("/.well-known/oauth-authorization-server")
    def oauth():
        return dict(issuer=issuer, authorization_endpoint=issuer+"/authorize", token_endpoint=issuer+"/token",
                    client_id_metadata_document_supported=True, authorization_response_iss_parameter_supported=True,
                    token_endpoint_auth_methods_supported=["none"], scopes_supported=[SCOPE],
                    response_types_supported=["code"], grant_types_supported=["authorization_code", "refresh_token"],
                    code_challenge_methods_supported=[METHOD])

    @router.api_route("/authorize", methods=["GET", "POST"])
    async def authorize(request: Request):
        q = request.query_params
        if (q.get("client_id") != CLIENT or q.get("redirect_uri") != REDIRECT
                or q.get("response_type") != "code" or q.get("code_challenge_method") != METHOD
                or q.get("resource", resource) != resource or q.get("scope", SCOPE) != SCOPE
                or not re.fullmatch(r"[\w-]{43}", q.get("code_challenge", ""), re.ASCII)):
            raise HTTPException(400, "Неверные параметры подключения ChatGPT")
        headers = {**NO_CACHE, "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
                   "Referrer-Policy": "same-origin"}
        error = ""
        if request.method == "POST":
            if request.headers.get("origin") != issuer:
                return HTMLResponse(
                    '<meta charset="utf-8"><p>Браузер не подтвердил адрес страницы. '
                    'Открой подключение заново из ChatGPT. Код не использован.</p>',
                    status_code=403, headers=headers)
            pin = (await form(request)).get("pin", "").strip().lower()
            with sessions.begin() as db:
                row = db.scalar(select(Connection).where(Connection.pending == digest(pin),
                    Connection.challenge.is_(None), Connection.deadline > time.time()).with_for_update())
                if row and (not owner or row.user_id == owner):
                    code = secrets.token_urlsafe(32)
                    row.pending = digest(code)
                    row.challenge = q["code_challenge"]
                    row.deadline = int(time.time()) + 120
                    return RedirectResponse(REDIRECT+"?"+urlencode(dict(code=code, state=q.get("state",""),
                                                                        iss=issuer)), 303, headers=headers)
            error = "Код неверный или устарел. Получи новый в мини-приложении."
        return HTMLResponse("""<!doctype html><html lang="ru"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1"><title>Рядом · ChatGPT</title>
        <style>body{background:#f7f8f2;color:#263c32;font:16px/1.5 system-ui;margin:10vh auto;padding:20px;max-width:400px}
        form{background:white;border-radius:22px;padding:24px}input,button{box-sizing:border-box;width:100%;padding:14px;
        border:1px solid #ccd7ca;border-radius:12px;font:inherit;margin:8px 0}button{background:#42694f;color:white}</style>
        <form method="post"><h2>Рядом · ChatGPT</h2>Разрешить ChatGPT добавлять записи КПТ и СМЭР?
        Чтение и удаление записей недоступны.<p>В Telegram открой «Психотерапия» → «Подключить ChatGPT» и получи код.
        Вводи его здесь, только если сама начала подключение в ChatGPT.</p>
        <label>Одноразовый код<input name="pin" required autocomplete="off" maxlength="32"></label>
        <button>Разрешить запись</button>""" + error + "</form></html>", headers=headers)

    @router.post("/token")
    async def token(request: Request):
        data = await form(request)
        invalid = JSONResponse({"error":"invalid_grant"}, 400, headers=NO_CACHE)
        if (data.get("client_id") != CLIENT or data.get("resource", resource) != resource
                or data.get("scope", SCOPE) != SCOPE):
            return invalid
        now = int(time.time())
        with sessions.begin() as db:
            if data.get("grant_type") == "authorization_code":
                verifier = data.get("code_verifier", "")
                if not re.fullmatch(r"[a-zA-Z0-9._~-]{43,128}", verifier) or data.get("redirect_uri") != REDIRECT:
                    return invalid
                proof = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
                row = db.scalar(select(Connection).where(Connection.pending == digest(data.get("code","")),
                    Connection.deadline > now, Connection.challenge == proof).with_for_update())
                if row:
                    row.pending = row.challenge = None
            elif data.get("grant_type") == "refresh_token":
                row = db.scalar(select(Connection).where(Connection.refresh == digest(data.get("refresh_token","")),
                    Connection.refresh_until > now).with_for_update())
            else:
                return invalid
            if not row or (owner and row.user_id != owner):
                return invalid
            access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            row.access, row.refresh = digest(access), digest(refresh)
            row.expires, row.refresh_until = now+3600, now+90*86400
        return JSONResponse(dict(access_token=access, token_type="Bearer", expires_in=3600,
                                 refresh_token=refresh, scope=SCOPE), headers=NO_CACHE)

    @router.post("/mcp")
    def mcp(message: dict, request: Request):
        ident = message.get("id")
        def result(value):
            return {"jsonrpc":"2.0", "id":ident, "result":value}

        def reply(text, error=False):
            return result({"content":[{"type":"text", "text":text}], "isError":error})

        method = message.get("method")
        args = message.get("params") or {}
        if "id" not in message:
            return Response(status_code=202)
        if method == "initialize":
            version = args.get("protocolVersion")
            return result(dict(protocolVersion=version if version in ("2025-11-25","2025-06-18","2025-03-26")
                               else "2025-06-18", capabilities={"tools":{}},
                               instructions=INSTRUCTIONS,
                               serverInfo={"name":"ryadom-diaries","version":"1.2.0"}))
        if method == "ping":
            return result({})
        if method == "tools/list":
            return result({"tools": catalog})
        if method == "tools/call" and args.get("name") == "start_interview":
            values = args.get("arguments")
            diary = values.get("diary") if isinstance(values, dict) else None
            if diary not in ("cbt","smer"):
                return reply("Уточни, какой дневник нужен — КПТ или СМЭР.", True)
            questions = INTERVIEWS[diary]
            guide = (
                "Веди опрос в этом чате. Не показывай весь список и технические имена полей. "
                "Скажи, что любой вопрос можно пропустить. Задай только первый вопрос без ответа "
                "и жди. Далее по одному пункту за сообщение. Учитывай ответы сразу на несколько "
                "пунктов, не повторяй их. По «пропусти» переходи дальше, по «хватит» покажи "
                "заполненную часть, по «отмена» остановись без записи. Не додумывай ответы.\n"
            )
            guide += "\n".join(f"{key} — {question}" for key, question in questions)
            if diary == "smer":
                guide += ("\nЕсли реакция стала триггером следующего этапа, предложи разобрать "
                          "его по тем же пунктам. Сохрани цепочку в одном массиве stages, "
                          "используй названия этапов пользователя или оставь stage пустым.")
            return reply(guide + "\nПокажи черновик на русском и спроси «Сохранить или что-то поправим?». "
                         "Учитывай правки. Только после согласия вызови один раз save_" + diary + ".")
        if method != "tools/call" or args.get("name") not in ("save_cbt","save_smer"):
            return {"jsonrpc":"2.0","id":ident,"error":{"code":-32601,"message":"Unknown method or tool"}}
        scheme, _, bearer = request.headers.get("authorization","").partition(" ")
        with sessions.begin() as db:
            row = db.scalar(select(Connection).where(Connection.access == digest(bearer),
                            Connection.expires > time.time()).with_for_update())
            if scheme.lower() != "bearer" or not row or (owner and row.user_id != owner):
                prompt = challenge + ', error="invalid_token", error_description="Connect your Telegram diary"'
                error = reply("Подключи дневник через Telegram.", True)
                error["result"]["_meta"] = {"mcp/www_authenticate": [prompt]}
                return error
            values = args.get("arguments")
            if not isinstance(values, dict) or "kind" in values:
                return reply("Проверь поля записи.", True)
            kind = args["name"].removeprefix("save_")
            try:
                raw = values.pop("day", None)
                day = datetime.now(ZoneInfo(row.zone)).date() if raw is None else date.fromisoformat(raw)
                content = (CBT if kind=="cbt" else SMER)(kind=kind, **values)
            except (TypeError, ValueError):
                return reply("Проверь дату, непустые поля и оценки SUDS от 0 до 100.", True)
            db.add(TherapyEntry(user_id=row.user_id, day=day, content=content.model_dump()))
        label = "КПТ" if kind=="cbt" else "СМЭР"
        return reply(f"Запись {label} сохранена за {day:%d.%m.%Y}.")

    return router


async def form(request):
    body = await request.body()
    if len(body) > 16384:
        raise HTTPException(413)
    return {k:v[0] for k,v in parse_qs(body.decode()).items()}
