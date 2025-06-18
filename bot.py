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
        logging.info("Found %d changes. Preparing to send notification(s) to Discord.", len(changes))
        channel = bot.get_channel(DISCORD_CHANNEL_ID)

        if not channel:
            logging.error("Could not find the channel with ID %s", DISCORD_CHANNEL_ID)
            return

        changes_for_current_message = []
        current_length = 0
        total_changes = len(changes)
        message_part = 1

        for change in changes:
            change_len = len(change)

            if change_len > 1024:
                if changes_for_current_message:
                    title = f"🚨 Moodle Course Update (Part {message_part})"
                    desc = f"Updates before a very long entry ({len(changes_for_current_message)} of {total_changes} total)."
                    embed = discord.Embed(title=title, description=desc, color=discord.Color.blue())
                    embed.add_field(name="Changes", value="\n".join(changes_for_current_message), inline=False)
                    await channel.send(embed=embed)
                    changes_for_current_message = []
                    current_length = 0
                    message_part += 1
                await channel.send(f"**Long Update Detected (Part {message_part}):**")

                for i in range(0, change_len, 1900):
                    await channel.send(change[i:i+1900])

                message_part += 1
                continue

            if current_length + change_len > 1024:
                title = f"🚨 Moodle Course Update (Part {message_part})"
                desc = f"Showing {len(changes_for_current_message)} of {total_changes} total updates."
                embed = discord.Embed(title=title, description=desc, color=discord.Color.blue())
                embed.add_field(name="Changes", value="\n".join(changes_for_current_message), inline=False)
                await channel.send(embed=embed)
                changes_for_current_message = [change]
                current_length = change_len
                message_part += 1
            else:
                changes_for_current_message.append(f"- {change}")
                current_length += change_len + 2

        if changes_for_current_message:
            title = "🚨 Moodle Course Update Detected!" if message_part == 1 else f"🚨 Moodle Course Update (Part {message_part})"
            embed = discord.Embed(
                title=title,
                description=f"Found **{total_changes}** new update(s) in your monitored courses.",
                color=discord.Color.blue(),
                timestamp=datetime.utcnow()
            )
            embed.add_field(name="Changes", value="\n".join(changes_for_current_message), inline=False)
            embed.set_footer(text="Moodle Monitor Bot")

            await channel.send(embed=embed)
    else:
        logging.info("No changes detected since the last check.")

@check_for_updates.before_loop
async def before_check():
    """Wait until the bot is fully ready before starting the loop."""
    await bot.wait_until_ready()

# --- Run the Bot ---
if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)




