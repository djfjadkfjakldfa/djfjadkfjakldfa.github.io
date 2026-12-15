from __future__ import annotations

import os
import discord
from discord import app_commands
from discord.ext import commands


def get_verify_landing_url() -> str:
    host = os.getenv("HOST", "127.0.0.1")
    port = os.getenv("PORT", "8080")
    return f"http://{host}:{port}/verify"


class VerifyCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="인증패널", description="웹사이트 인증 패널을 생성합니다.")
    @app_commands.default_permissions(administrator=True)
    async def verify_panel(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="계정 인증",
            description="아래 **인증하기** 버튼을 눌러 인증 페이지로 이동한 뒤 인증을 완료해 주세요.",
            color=discord.Color.light_grey(),
        )
        view = discord.ui.View(timeout=None)
        view.add_item(
            discord.ui.Button(
                label="인증하기",
                url=get_verify_landing_url(),
            )
        )
        await interaction.response.send_message(embed=embed, view=view)


async def setup(bot: commands.Bot):
    await bot.add_cog(VerifyCog(bot))