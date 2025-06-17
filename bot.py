import discord
from discord.ext import tasks, commands
import os
import logging
from dotenv import load_dotenv
from datetime import datetime, timezone
import asyncio

from moodle_fetcher import run_check
load_dotenv()
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

DISCORD_TOKEN = os.getenv('DISCORD_TOKEN')
DISCORD_CHANNEL_ID = int(os.getenv('DISCORD_CHANNEL_ID'))
MOODLE_USERNAME = os.getenv('USERNAME')
MOODLE_PASSWORD = os.getenv('PASSWORD')
TARGET_COURSE_IDS = [item.strip() for item in os.getenv('TARGET_COURSE_IDS', '').split(',')]
CHECK_INTERVAL_MINUTES = int(os.getenv('CHECK_INTERVAL_MINUTES', '30'))

if not all([DISCORD_TOKEN, DISCORD_CHANNEL_ID, MOODLE_USERNAME, MOODLE_PASSWORD, TARGET_COURSE_IDS]):
    logging.critical("CRITICAL: One or more required environment variables are missing. Check your .env file.")

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)

@bot.event
async def on_ready():
    """Event that runs when the bot is connected and ready."""
    logging.info(f'Logged in as {bot.user.name} (ID: {bot.user.id})')
    logging.info('Starting Moodle update checker...')
    check_for_updates.start()

@tasks.loop(minutes=CHECK_INTERVAL_MINUTES)
async def check_for_updates():
    """The main task that runs periodically to check for Moodle updates."""
    logging.info(f"Running scheduled check for course updates...")

    # The run_check function performs blocking I/O (requests), so we run it in an executor
    # to avoid freezing the bot's event loop.
    try:
        changes = await bot.loop.run_in_executor(
            None,  # Use the default executor
            run_check,
            MOODLE_USERNAME,
            MOODLE_PASSWORD,
            TARGET_COURSE_IDS
        )
    except Exception as e:
        logging.error("An unexpected error occurred during the check: %s", e, exc_info=True)
        changes = []


    if changes:
        logging.info("Found %d changes. Sending notification to Discord.", len(changes))
        channel = bot.get_channel(DISCORD_CHANNEL_ID)
        if isinstance(channel, discord.TextChannel):
            embed = discord.Embed(
                title="🚨 Moodle Course Update Detected!",
                description=f"Found **{len(changes)}** new update(s) in your monitored courses.",
                color=discord.Color.blue(),
                timestamp=datetime.utcnow()
            )
            change_text = "\n".join([f"- {change}" for change in changes])
            if len(change_text) > 4000:
                 change_text = change_text[:4000] + "\n... (message truncated)"

            embed.add_field(name="Changes", value=change_text, inline=False)
            embed.set_footer(text="Moodle Monitor Bot")

            await channel.send(embed=embed)
        else:
            logging.error(f"Could not find a valid TextChannel with ID {DISCORD_CHANNEL_ID}")
    else:
        logging.info("No changes detected since the last check.")

@check_for_updates.before_loop
async def before_check():
    """Wait until the bot is fully ready before starting the loop."""
    await bot.wait_until_ready()

# --- Run the Bot ---
if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)




