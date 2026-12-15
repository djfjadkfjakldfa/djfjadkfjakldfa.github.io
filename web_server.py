from __future__ import annotations

import os
import re
import secrets
from typing import Dict, Tuple
from urllib.parse import urlencode
import aiohttp
from aiohttp import web
import jinja2
import discord


DISCORD_API_BASE = "https://discord.com/api/v10"


def build_oauth_url(state: str = "") -> str:
    client_id = os.environ["CLIENT_ID"]
    redirect_uri = os.environ["REDIRECT_URI"]
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "identify email guilds.join",
    }
    if state:
        params["state"] = state
    return f"https://discord.com/oauth2/authorize?{urlencode(params)}"


def extract_client_ip(request: web.Request) -> str:
    cf_ip = request.headers.get("CF-Connecting-IP", "").strip()
    if cf_ip:
        return cf_ip

    xff = request.headers.get("X-Forwarded-For", "").strip()
    if xff:
        return xff.split(",")[0].strip()

    x_real_ip = request.headers.get("X-Real-IP", "").strip()
    if x_real_ip:
        return x_real_ip

    peer = request.remote or "알 수 없음"
    return peer


def estimate_region(ip: str) -> str:
    if ip in ("127.0.0.1", "::1", "localhost") or ip.startswith("192.168.") or ip.startswith("10."):
        return "로컬 환경 (예상지역 확인 불가)"
    return "외부 네트워크 (IP 기반 예상지역 미확인)"


def parse_user_device(user_agent: str) -> str:
    ua = user_agent or ""
    ua_lower = ua.lower()

    if not ua:
        return "알 수 없음"

    if "iphone" in ua_lower:
        os_name = "iPhone (iOS)"
    elif "ipad" in ua_lower:
        os_name = "iPad (iPadOS)"
    elif "android" in ua_lower:
        os_name = "Android"
    elif "windows" in ua_lower:
        os_name = "Windows PC"
    elif "macintosh" in ua_lower or "mac os x" in ua_lower:
        os_name = "macOS"
    elif "linux" in ua_lower:
        os_name = "Linux"
    else:
        os_name = "기타 기기"

    if "edg/" in ua_lower or "edge/" in ua_lower:
        browser = "Edge"
    elif "whale/" in ua_lower:
        browser = "Whale"
    elif "opr/" in ua_lower or "opera" in ua_lower:
        browser = "Opera"
    elif "chrome/" in ua_lower or "crios/" in ua_lower:
        browser = "Chrome"
    elif "firefox/" in ua_lower or "fxios/" in ua_lower:
        browser = "Firefox"
    elif "safari/" in ua_lower and "chrome" not in ua_lower:
        browser = "Safari"
    else:
        browser = "기타 브라우저"

    return f"{os_name} · {browser}"


async def assign_verify_role(bot: discord.Client, user_id: int) -> Tuple[bool, str]:
    guild_id_raw = os.getenv("VERIFY_GUILD_ID", "").strip()
    role_id_raw = os.getenv("VERIFY_ROLE_ID", "").strip()
    if not guild_id_raw or not role_id_raw:
        return True, ""

    guild = bot.get_guild(int(guild_id_raw))
    if guild is None:
        return False, "인증 역할을 지급할 서버를 찾지 못했습니다. 관리자에게 문의해 주세요."

    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.NotFound:
            return False, "인증 서버에 먼저 입장한 뒤 다시 인증해 주세요."
        except discord.Forbidden:
            return False, "봇에게 멤버 조회 권한이 없습니다."

    role = guild.get_role(int(role_id_raw))
    if role is None:
        return False, "설정된 인증 역할을 서버에서 찾을 수 없습니다."

    try:
        await member.add_roles(role, reason="웹 인증 완료 역할 지급")
        return True, ""
    except discord.Forbidden:
        return False, "역할을 지급할 권한이 부족합니다. 봇 역할 순서를 확인해 주세요."


async def send_verify_log(
    bot: discord.Client,
    user_id: str,
    username: str,
    email: str,
    ip: str,
    region: str,
    device: str,
):
    log_channel_id = os.getenv("VERIFY_LOG_CHANNEL_ID", "").strip()
    if not log_channel_id.isdigit():
        return

    channel = bot.get_channel(int(log_channel_id))
    if channel is None:
        return

    embed = discord.Embed(
        title="사용자 인증 로그",
        color=discord.Color.light_grey(),
    )
    embed.add_field(name="인증 유저", value=f"<@{user_id}> (`{username}` / `{user_id}`)", inline=False)
    embed.add_field(name="이메일", value=f"`{email or '미제공'}`", inline=False)
    embed.add_field(name="IP", value=f"`{ip}`", inline=True)
    embed.add_field(name="예상지역", value=f"`{region}`", inline=True)
    embed.add_field(name="유저기기", value=f"`{device}`", inline=False)

    await channel.send(embed=embed)


async def start_web_server(bot: discord.Client, db):
    jinja_env = jinja2.Environment(
        loader=jinja2.FileSystemLoader("templates"),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
    )
    app = web.Application()
    # state -> {"ip": ..., "region": ..., "device": ...}
    pending_states: Dict[str, Dict[str, str]] = {}

    def render_template(name: str, **context) -> web.Response:
        template = jinja_env.get_template(name)
        rendered = template.render(**context)
        if name == "index.html":
            auth_target = context.get("auth_url", "/auth")
            rendered = re.sub(r'href="#"', f'href="{auth_target}"', rendered, count=1)
        return web.Response(text=rendered, content_type="text/html")

    async def index_handler(request: web.Request) -> web.Response:
        state = secrets.token_urlsafe(16)
        ip = extract_client_ip(request)
        region = estimate_region(ip)
        device = parse_user_device(request.headers.get("User-Agent", ""))
        pending_states[state] = {"ip": ip, "region": region, "device": device}
        return render_template("index.html", auth_url=f"/auth?state={state}")

    async def verify_page_handler(request: web.Request) -> web.Response:
        state = request.query.get("state") or secrets.token_urlsafe(16)
        if state not in pending_states:
            ip = extract_client_ip(request)
            region = estimate_region(ip)
            device = parse_user_device(request.headers.get("User-Agent", ""))
            pending_states[state] = {"ip": ip, "region": region, "device": device}
        return render_template("index.html", auth_url=f"/auth?state={state}")

    async def auth_redirect_handler(request: web.Request) -> web.Response:
        state = request.query.get("state") or secrets.token_urlsafe(16)
        if state not in pending_states:
            ip = extract_client_ip(request)
            region = estimate_region(ip)
            device = parse_user_device(request.headers.get("User-Agent", ""))
            pending_states[state] = {"ip": ip, "region": region, "device": device}
        raise web.HTTPFound(location=build_oauth_url(state=state))

    async def callback_handler(request: web.Request) -> web.Response:
        error = request.query.get("error")
        if error:
            return render_template(
                "error.html",
                message=f"디스코드 인증이 취소되었거나 실패했습니다. ({error})",
            )

        code = request.query.get("code")
        if not code:
            return render_template(
                "error.html",
                message="인증 코드가 전달되지 않았습니다. 다시 시도해 주세요.",
            )

        state = request.query.get("state", "")
        meta = pending_states.pop(state, None)
        if meta is None:
            ip = extract_client_ip(request)
            region = estimate_region(ip)
            device = parse_user_device(request.headers.get("User-Agent", ""))
        else:
            ip = meta["ip"]
            region = meta["region"]
            device = meta["device"]

        client_id = os.environ["CLIENT_ID"]
        client_secret = os.environ["CLIENT_SECRET"]
        redirect_uri = os.environ["REDIRECT_URI"]

        async with aiohttp.ClientSession() as session:
            token_res = await session.post(
                f"{DISCORD_API_BASE}/oauth2/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if token_res.status != 200:
                return render_template(
                    "error.html",
                    message="토큰 발급 중 오류가 발생했습니다. 다시 시도해 주세요.",
                )

            token_data = await token_res.json()
            access_token = token_data.get("access_token")
            refresh_token = token_data.get("refresh_token")

            user_res = await session.get(
                f"{DISCORD_API_BASE}/users/@me",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if user_res.status != 200:
                return render_template(
                    "error.html",
                    message="디스코드 사용자 정보를 불러오지 못했습니다.",
                )

            user_data = await user_res.json()

        user_id = str(user_data["id"])
        username = user_data.get("global_name") or user_data.get("username") or user_id
        email = user_data.get("email")

        await db.upsert_user(
            user_id=user_id,
            username=username,
            email=email,
            access_token=access_token,
            refresh_token=refresh_token,
        )

        role_ok, role_err = await assign_verify_role(bot, int(user_id))
        if not role_ok:
            return render_template("error.html", message=role_err)

        await send_verify_log(
            bot=bot,
            user_id=user_id,
            username=username,
            email=email or "",
            ip=ip,
            region=region,
            device=device,
        )

        return render_template("success.html", username=username)

    app.router.add_get("/", index_handler)
    app.router.add_get("/verify", verify_page_handler)
    app.router.add_get("/auth", auth_redirect_handler)
    app.router.add_get("/login", auth_redirect_handler)
    app.router.add_get("/callback", callback_handler)

    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8080"))

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host=host, port=port)
    await site.start()
    print(f"[WEB] 인증 서버 실행 중: http://{host}:{port}")
    return runner