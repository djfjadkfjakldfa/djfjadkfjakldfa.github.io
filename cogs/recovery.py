from __future__ import annotations

import os
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands


DISCORD_API_BASE = "https://discord.com/api/v10"


class RecoveryModal(discord.ui.Modal, title="복구키 사용"):
    key_input = discord.ui.TextInput(
        label="복구키",
        placeholder="예: REC-A1B2C3D4-E5F6",
        required=True,
        max_length=64,
    )
    guild_id_input = discord.ui.TextInput(
        label="길드ID",
        placeholder="복구할 디스코드 서버 ID를 입력하세요",
        required=True,
        max_length=32,
    )

    def __init__(self, bot: commands.Bot):
        super().__init__()
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        key_code = self.key_input.value.strip()
        guild_id_str = self.guild_id_input.value.strip()

        if not guild_id_str.isdigit():
            await interaction.followup.send("올바른 숫자 형태의 길드ID를 입력해 주세요.", ephemeral=True)
            return

        guild_id = int(guild_id_str)
        target_guild = self.bot.get_guild(guild_id)

        if target_guild is None:
            await interaction.followup.send(
                "봇이 해당 서버에 들어가 있지 않습니다. 봇을 추가하고 다시 시도해 주세요. (사용한 키는 반납되었습니다.)",
                ephemeral=True,
            )
            return

        claimed = await self.bot.db.claim_recovery_key(
            key_code=key_code,
            used_by=str(interaction.user.id),
            target_guild_id=str(guild_id),
        )
        if not claimed:
            await interaction.followup.send(
                "존재하지 않거나 이미 사용 중인 복구키입니다.",
                ephemeral=True,
            )
            return

        if self.bot.get_guild(guild_id) is None:
            await self.bot.db.refund_recovery_key(key_code)
            await interaction.followup.send(
                "봇이 해당 서버에 들어가 있지 않습니다. 봇을 추가하고 다시 시도해 주세요. (사용한 키는 반납되었습니다.)",
                ephemeral=True,
            )
            return

        member_limit = int(claimed["member_count"])
        users = await self.bot.db.get_users_for_recovery(limit=member_limit)

        success_count = 0
        failed_count = 0
        duplicate_count = 0

        bot_token = os.environ["DISCORD_TOKEN"]
        headers = {
            "Authorization": f"Bot {bot_token}",
            "Content-Type": "application/json",
        }

        async with aiohttp.ClientSession() as session:
            for user in users:
                uid = int(user["user_id"])
                access_token = user["access_token"]

                if target_guild.get_member(uid) is not None:
                    duplicate_count += 1
                    continue

                url = f"{DISCORD_API_BASE}/guilds/{guild_id}/members/{uid}"
                payload = {"access_token": access_token}

                async with session.put(url, json=payload, headers=headers) as resp:
                    if resp.status in (201, 204):
                        success_count += 1
                    elif resp.status == 200:
                        duplicate_count += 1
                    else:
                        failed_count += 1

        await self._send_recovery_log(
            guild_id=guild_id,
            guild_name=target_guild.name,
            user=interaction.user,
            key_code=key_code,
            success_count=success_count,
            failed_count=failed_count,
            duplicate_count=duplicate_count,
        )

        await interaction.followup.send(
            f"복구 처리가 완료되었습니다.\n"
            f"- 성공: **{success_count}명**\n"
            f"- 실패: **{failed_count}명**\n"
            f"- 중복(이미 참여 중): **{duplicate_count}명**",
            ephemeral=True,
        )

    async def _send_recovery_log(
        self,
        guild_id: int,
        guild_name: str,
        user: discord.abc.User,
        key_code: str,
        success_count: int,
        failed_count: int,
        duplicate_count: int,
    ):
        log_channel_id = os.getenv("RECOVERY_LOG_CHANNEL_ID", "").strip()
        if not log_channel_id.isdigit():
            return

        channel = self.bot.get_channel(int(log_channel_id))
        if channel is None:
            return

        embed = discord.Embed(
            title="멤버 복구 로그",
            color=discord.Color.light_grey(),
        )
        embed.add_field(name="사용한 유저", value=f"{user.mention} (`{user.id}`)", inline=False)
        embed.add_field(name="길드ID", value=f"`{guild_id}` ({guild_name})", inline=False)
        embed.add_field(name="성공 인원수", value=f"**{success_count}명**", inline=True)
        embed.add_field(name="실패 인원수", value=f"**{failed_count}명**", inline=True)
        embed.add_field(name="중복 인원수", value=f"**{duplicate_count}명**", inline=True)
        embed.set_footer(text=f"사용된 키: {key_code}")

        await channel.send(embed=embed)


class RecoveryPanelView(discord.ui.View):
    def __init__(self, bot: commands.Bot):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(
        label="사용하기",
        style=discord.ButtonStyle.secondary,
        custom_id="recovery_use_button",
    )
    async def use_key_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RecoveryModal(self.bot))


class RecoveryCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="복구키", description="인증된 유저 수 이하로 복구키를 생성합니다.")
    @app_commands.describe(인원_개수="복구할 인원 수 (현재 인증된 유저 수 이하)")
    @app_commands.default_permissions(administrator=True)
    async def create_key(
        self,
        interaction: discord.Interaction,
        인원_개수: app_commands.Range[int, 1, 10000],
    ):
        verified_count = await self.bot.db.get_verified_user_count()
        if verified_count <= 0:
            await interaction.response.send_message(
                "현재 인증된 유저가 없습니다. 인증된 유저가 생긴 뒤 다시 시도해 주세요.",
                ephemeral=True,
            )
            return

        if 인원_개수 > verified_count:
            await interaction.response.send_message(
                f"현재 인증된 유저 수(**{verified_count}명**)를 초과할 수 없습니다. **{verified_count}명** 이하로 입력해 주세요.",
                ephemeral=True,
            )
            return

        key_code = await self.bot.db.create_recovery_key(member_count=인원_개수)
        await interaction.response.send_message(
            f"복구키가 생성되었습니다.\n- 키: `{key_code}`\n- 대상 인원 수: **{인원_개수}명** (현재 인증 인원: {verified_count}명)",
            ephemeral=True,
        )

    @app_commands.command(name="복구패널", description="복구키를 사용할 수 있는 패널을 생성합니다.")
    @app_commands.default_permissions(administrator=True)
    async def recovery_panel(self, interaction: discord.Interaction):
        recoverable_count = await self.bot.db.get_verified_user_count()
        embed = discord.Embed(
            title="서버 복구 패널",
            description=(
                "아래 **사용하기** 버튼을 눌러 복구키와 대상 길드ID를 입력해 주세요.\n\n"
                f"현재 복구 가능 인원: **{recoverable_count}명**"
            ),
            color=discord.Color.light_grey(),
        )
        view = RecoveryPanelView(self.bot)
        await interaction.response.send_message(embed=embed, view=view)


async def setup(bot: commands.Bot):
    await bot.add_cog(RecoveryCog(bot))