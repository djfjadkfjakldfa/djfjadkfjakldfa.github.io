import asyncio
import os
from dotenv import load_dotenv
import discord
from discord.ext import commands

from database import Database
from web_server import start_web_server
from cogs.recovery import RecoveryPanelView


load_dotenv()


class RecoveryBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(command_prefix="!", intents=intents)
        self.db = Database(os.getenv("DB_PATH", "recovery_bot.db"))
        self.web_runner = None

    async def setup_hook(self):
        await self.db.init_db()
        await self.load_extension("cogs.verify")
        await self.load_extension("cogs.recovery")
        self.add_view(RecoveryPanelView(self))
        await self.tree.sync()
        self.web_runner = await start_web_server(self, self.db)

    async def close(self):
        if self.web_runner is not None:
            await self.web_runner.cleanup()
        await super().close()


async def main():
    token = os.environ["DISCORD_TOKEN"]
    bot = RecoveryBot()
    await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())