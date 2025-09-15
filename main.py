import os
import re
import json
import asyncio
import logging
from datetime import datetime
from typing import Optional, List, Dict
import random

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.types import DocumentAttributeAnimated, DocumentAttributeSticker
from dotenv import load_dotenv
from openai import OpenAI
from PIL import Image
import aiofiles
import requests

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('userbot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

class TelegramUserbot:
    def __init__(self):
        # Telegram credentials - MUST be set via environment variables
        api_id_str = os.getenv('TELEGRAM_API_ID')
        self.api_hash = os.getenv('TELEGRAM_API_HASH')
        self.session_string = os.getenv('TELEGRAM_SESSION_STRING')
        
        # Validate and convert required environment variables
        if not all([api_id_str, self.api_hash, self.session_string]):
            raise ValueError("Missing required environment variables: TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_SESSION_STRING")
        
        self.api_id = int(api_id_str)
        
        # Group IDs - MUST be set via environment variables
        source_id_str = os.getenv('SOURCE_GROUP_ID')
        target_id_str = os.getenv('TARGET_GROUP_ID')
        self.referral_link = os.getenv('REFERRAL_LINK')
        
        # Validate required environment variables
        if not all([source_id_str, target_id_str, self.referral_link]):
            raise ValueError("Missing required environment variables: SOURCE_GROUP_ID, TARGET_GROUP_ID, REFERRAL_LINK")
        
        self.source_group_id = int(source_id_str)
        self.target_group_id = int(target_id_str)
        
        # OpenAI setup with validation
        # the newest OpenAI model is "gpt-5" which was released August 7, 2025.
        # do not change this unless explicitly requested by the user
        openai_api_key = os.getenv('OPENAI_API_KEY')
        if not openai_api_key or not openai_api_key.startswith('sk-'):
            raise ValueError("Missing or invalid OPENAI_API_KEY environment variable. Must start with 'sk-'")
        self.openai_client = OpenAI(api_key=openai_api_key)
        
        # Initialize client with StringSession
        self.client = TelegramClient(
            StringSession(self.session_string), 
            self.api_id, 
            self.api_hash
        )
        
        # Betting state
        self.betting_state = {
            'last_bet': None,
            'loss_count': 0,
            'current_multiplier': 1,
            'base_amount': 100  # Default base betting amount
        }
        
        # Poll vote tracking - keyed by message_id
        self.poll_votes = {}
        
        # Common referral patterns
        self.referral_patterns = [
            r'http[s]?://[^\s]+tashanwin\.win[^\s]*',
            r'http[s]?://[^\s]+\.win[^\s]*register[^\s]*',
            r'http[s]?://[^\s]+invitationCode[^\s]*',
            r'http[s]?://[^\s]+/#/register[^\s]*'
        ]
        
        # Win/Loss detection patterns
        self.win_patterns = [
            r'जीत गया', r'जीते', r'win', r'जीत', r'victory',
            r'profit', r'फायदा', r'success', r'successful'
        ]
        
        self.loss_patterns = [
            r'हार गया', r'हारे', r'loss', r'हार', r'lose',
            r'नुकसान', r'failed', r'गलत'
        ]
        
        # Promotional messages templates
        self.promotional_messages = [
            "Aap bhi yahan join karke tagda profit kama sakte hain! Join now ➡",
            "Ye opportunity miss mat kariye! Yahan se paisa kamane ka best chance hai ➡",
            "Join kijiye aur dekhiye kitna profit mil sakta hai! Link ➡",
            "Aaj hi start kariye aur paise kamana shuru kariye! ➡",
            "Tagda profit ka time hai! Jaldi join kariye ➡"
        ]

    async def start(self):
        """Start the userbot"""
        try:
            logger.info("Starting Telegram Userbot...")
            
            # Connect using session string
            await self.client.start()
            
            # Verify connection
            me = await self.client.get_me()
            logger.info(f"Successfully connected as: {getattr(me, 'username', None) or getattr(me, 'first_name', 'Unknown')}")
            
            # Register event handlers
            self.register_handlers()
            
            logger.info("Userbot started successfully! Monitoring messages...")
            await self.client.run_until_disconnected()
            
        except Exception as e:
            logger.error(f"Failed to start userbot: {e}")
            await asyncio.sleep(10)
            await self.reconnect()

    def register_handlers(self):
        """Register message event handlers"""
        
        @self.client.on(events.NewMessage(chats=[self.source_group_id]))
        async def handle_source_message(event):
            """Handle messages from source group"""
            try:
                message = event.message
                
                # Skip if message is from self
                me = await self.client.get_me()
                if message.sender_id == getattr(me, 'id', None):
                    return
                
                logger.info(f"Processing message from source group: {message.text[:100] if message.text else 'Media'}")
                
                # Process message
                await self.process_message(message)
                
            except Exception as e:
                logger.error(f"Error handling source message: {e}")
        
        @self.client.on(events.CallbackQuery)
        async def handle_poll_callback(event):
            """Handle poll button callbacks with vote tracking"""
            try:
                data = event.data.decode('utf-8')
                user = await event.get_sender()
                user_id = getattr(user, 'id', None)
                username = getattr(user, 'username', None) or getattr(user, 'first_name', 'Unknown')
                message_id = event.message_id
                
                # Initialize poll tracking for this message if not exists
                if message_id not in self.poll_votes:
                    self.poll_votes[message_id] = {'win': set(), 'lose': set()}
                
                poll_data = self.poll_votes[message_id]
                
                # Check for duplicate vote
                if user_id in poll_data['win'] or user_id in poll_data['lose']:
                    await event.answer("You already voted in this poll!", alert=True)
                    return
                
                # Record vote
                if data in ['win', 'lose']:
                    poll_data[data].add(user_id)
                    
                    # Update button text with vote counts
                    win_count = len(poll_data['win'])
                    lose_count = len(poll_data['lose'])
                    
                    try:
                        from telethon.tl.custom import Button
                        
                        # Update message with new vote counts
                        await event.edit(
                            event.message.text,
                            buttons=[
                                [Button.inline(f"Win ✅ ({win_count})", b"win")],
                                [Button.inline(f"Lose ❌ ({lose_count})", b"lose")]
                            ]
                        )
                    except Exception as edit_error:
                        logger.warning(f"Could not update poll counts: {edit_error}")
                    
                    await event.answer(f"Vote recorded: {data.upper()}!")
                    logger.info(f"Poll vote: {data} from {username} - Win: {win_count}, Lose: {lose_count}")
                else:
                    await event.answer("Invalid vote option")
                
            except Exception as e:
                logger.error(f"Error handling poll callback: {e}")

    async def process_message(self, message):
        """Process and rewrite message from source group"""
        try:
            # Check if it's a media message (image, GIF, sticker)
            if message.media:
                await self.handle_media_message(message)
            elif message.text:
                await self.handle_text_message(message)
                
        except Exception as e:
            logger.error(f"Error processing message: {e}")

    async def handle_text_message(self, message):
        """Handle text messages with AI rewriting"""
        try:
            original_text = message.text
            
            # AI rewrite the message
            rewritten_text = await self.rewrite_message_with_ai(original_text)
            
            # Replace referral links
            final_text = self.replace_referral_links(rewritten_text)
            
            # Add promotional message
            final_text = self.add_promotional_message(final_text)
            
            # Check for betting content and handle multipliers
            if await self.is_betting_message(original_text):
                await self.handle_betting_logic(original_text)
                
                # Create poll for betting
                await self.create_betting_poll()
            
            # Send to target group
            await self.client.send_message(self.target_group_id, final_text)
            logger.info(f"Message sent to target group: {final_text[:100]}...")
            
        except Exception as e:
            logger.error(f"Error handling text message: {e}")

    async def handle_media_message(self, message):
        """Handle media messages (images, GIFs, stickers)"""
        try:
            caption = message.text or ""
            
            # Check if it's a win amount photo
            if await self.is_win_photo(message):
                logger.info("Detected win amount photo")
                
                # Download and analyze the image
                photo_path = await message.download_media('temp_photo.jpg')
                
                # Send win photo to target group
                win_caption = await self.create_win_caption(caption)
                await self.client.send_file(
                    self.target_group_id, 
                    photo_path, 
                    caption=win_caption
                )
                
                # Send win GIF/sticker
                await self.send_win_celebration()
                
                # Reset loss count on win
                self.betting_state['loss_count'] = 0
                self.betting_state['current_multiplier'] = 1
                
                # Clean up
                if os.path.exists(photo_path):
                    os.remove(photo_path)
                    
            elif await self.is_loss_indication(message, caption):
                logger.info("Detected loss indication")
                
                # Update betting state
                self.betting_state['loss_count'] += 1
                self.betting_state['current_multiplier'] = self.calculate_multiplier()
                
                # Send encouragement message
                await self.send_loss_encouragement()
                
            else:
                # Regular media handling
                if caption:
                    rewritten_caption = await self.rewrite_message_with_ai(caption)
                    # Replace referral links in caption
                    rewritten_caption = self.replace_referral_links(rewritten_caption)
                    final_caption = self.add_promotional_message(rewritten_caption)
                else:
                    final_caption = self.add_promotional_message("")
                
                # Forward media with new caption
                await self.client.send_file(
                    self.target_group_id,
                    message.media,
                    caption=final_caption
                )
                
                # Create poll if it's betting-related media
                if await self.is_betting_message(caption or ""):
                    await self.create_betting_poll()
                
        except Exception as e:
            logger.error(f"Error handling media message: {e}")

    async def rewrite_message_with_ai(self, text: str) -> str:
        """Use AI to rewrite message naturally"""
        try:
            prompt = f"""
            Rewrite the following betting/gaming message in a natural, engaging way while preserving all key information, numbers, and formatting. 
            Make it sound human and conversational. Keep emojis and preserve the original meaning exactly.
            Keep it in the same language (Hindi/English mix if that's what it is).
            
            Original message: {text}
            
            Rewrite it to sound more natural and engaging while keeping all important details:
            """
            
            response = self.openai_client.chat.completions.create(
                model="gpt-5",  # the newest OpenAI model is "gpt-5" which was released August 7, 2025.
                messages=[{"role": "user", "content": prompt}],
                max_tokens=300,
                temperature=0.7
            )
            
            rewritten = response.choices[0].message.content
            if rewritten:
                rewritten = rewritten.strip()
            logger.info(f"AI rewrite: {text[:50]}... -> {rewritten[:50] if rewritten else 'None'}...")
            return rewritten or text
            
        except Exception as e:
            logger.error(f"Error rewriting message with AI: {e}")
            return text  # Return original text if AI fails

    def replace_referral_links(self, text: str) -> str:
        """Replace any referral links with the specified one"""
        if not text:
            return text
        for pattern in self.referral_patterns:
            text = re.sub(pattern, self.referral_link or "", text, flags=re.IGNORECASE)
        return text

    def add_promotional_message(self, text: str) -> str:
        """Add promotional message at the end"""
        promo = random.choice(self.promotional_messages)
        return f"{text}\n\n{promo} {self.referral_link}"

    async def is_betting_message(self, text: str) -> bool:
        """Check if message is related to betting"""
        betting_keywords = [
            'bet', 'बेट', 'game', 'गेम', 'play', 'खेल',
            'win', 'जीत', 'loss', 'हार', 'amount', 'रकम'
        ]
        return any(keyword in text.lower() for keyword in betting_keywords)

    async def handle_betting_logic(self, text: str):
        """Handle betting logic and multiplier calculation"""
        try:
            # Extract bet amount if mentioned
            amount_match = re.search(r'(\d+)', text)
            if amount_match:
                self.betting_state['base_amount'] = int(amount_match.group(1))
            
            # Check for win/loss in text
            is_win = any(re.search(pattern, text, re.IGNORECASE) for pattern in self.win_patterns)
            is_loss = any(re.search(pattern, text, re.IGNORECASE) for pattern in self.loss_patterns)
            
            if is_win:
                self.betting_state['loss_count'] = 0
                self.betting_state['current_multiplier'] = 1
                logger.info("Win detected - reset multiplier")
            elif is_loss:
                self.betting_state['loss_count'] += 1
                self.betting_state['current_multiplier'] = self.calculate_multiplier()
                logger.info(f"Loss detected - new multiplier: {self.betting_state['current_multiplier']}x")
                
        except Exception as e:
            logger.error(f"Error in betting logic: {e}")

    def calculate_multiplier(self) -> int:
        """Calculate betting multiplier based on losses (3x, 9x, 27x, 81x, ...)"""
        return 3 ** self.betting_state['loss_count']

    async def create_betting_poll(self):
        """Create a poll for Win/Lose options"""
        try:
            multiplier = self.betting_state['current_multiplier']
            suggested_amount = self.betting_state['base_amount'] * multiplier
            
            poll_question = f"Next bet prediction? (Suggested: {suggested_amount} - {multiplier}x multiplier)"
            
            # Create poll using simplified approach
            try:
                # Send poll question as message with inline buttons for now
                # This is a simpler implementation that avoids complex poll types
                from telethon.tl.custom import Button
                
                await self.client.send_message(
                    self.target_group_id,
                    poll_question,
                    buttons=[
                        [Button.inline("Win ✅", b"win")],
                        [Button.inline("Lose ❌", b"lose")]
                    ]
                )
            except Exception as poll_error:
                logger.warning(f"Could not create poll, sending as text: {poll_error}")
                # Fallback to simple message
                await self.client.send_message(
                    self.target_group_id,
                    f"{poll_question}\n\n✅ React with ✅ for Win\n❌ React with ❌ for Lose"
                )
            
            logger.info("Betting poll created")
            
        except Exception as e:
            logger.error(f"Error creating betting poll: {e}")

    async def is_win_photo(self, message) -> bool:
        """Check if message contains a win amount photo"""
        if not message.media:
            return False
            
        caption = message.text or ""
        
        # Check for win keywords in caption
        win_indicators = ['जीत', 'win', 'profit', 'फायदा', 'successful', 'victory']
        return any(indicator in caption.lower() for indicator in win_indicators)

    async def is_loss_indication(self, message, caption: str) -> bool:
        """Check if message indicates a loss"""
        loss_indicators = ['हार', 'loss', 'lose', 'नुकसान', 'failed', 'गलत']
        return any(indicator in caption.lower() for indicator in loss_indicators)

    async def create_win_caption(self, original_caption: str) -> str:
        """Create enhanced caption for win photos"""
        try:
            prompt = f"""
            Create an exciting and congratulatory message for a winning bet/game result.
            Original caption: {original_caption}
            
            Make it celebratory and engaging while keeping the original information. Use emojis appropriately.
            """
            
            response = self.openai_client.chat.completions.create(
                model="gpt-5",  # the newest OpenAI model is "gpt-5" which was released August 7, 2025.
                messages=[{"role": "user", "content": prompt}],
                max_tokens=200,
                temperature=0.8
            )
            
            enhanced_caption = response.choices[0].message.content
            if enhanced_caption:
                enhanced_caption = enhanced_caption.strip()
            return self.add_promotional_message(enhanced_caption or original_caption)
            
        except Exception as e:
            logger.error(f"Error creating win caption: {e}")
            return self.add_promotional_message(original_caption)

    async def send_win_celebration(self):
        """Send win celebration GIF/sticker"""
        try:
            win_messages = [
                "🎉 CONGRATULATIONS! 🎉\nBada win hua hai! 💰\nYe strategy kaam kar rahi hai! 🚀",
                "🔥 JACKPOT! 🔥\nWin hogaya! 💸\nNext bet ke liye ready ho jaiye! 🎯",
                "💰 BIG WIN! 💰\nProfit mil gaya! 🎊\nStrategy successful! ✅"
            ]
            
            celebration_msg = random.choice(win_messages)
            # Send win message with promotional link
            final_message = self.add_promotional_message(celebration_msg)
            await self.client.send_message(self.target_group_id, final_message)
            
            # Try to send a celebration sticker/GIF (placeholder for actual media)
            # You can replace this with actual GIF/sticker file path
            try:
                # Send celebration emoji as placeholder
                await self.client.send_message(self.target_group_id, "🎊🎉💰🚀")
            except Exception as media_error:
                logger.warning(f"Could not send win media: {media_error}")
            
        except Exception as e:
            logger.error(f"Error sending win celebration: {e}")

    async def send_loss_encouragement(self):
        """Send encouragement message after loss"""
        try:
            multiplier = self.betting_state['current_multiplier']
            suggested_amount = self.betting_state['base_amount'] * multiplier
            
            encouragement_messages = [
                f"💪 Don't worry! Next bet {multiplier}x multiplier ke saath! 🎯\nSuggested amount: {suggested_amount}\nRecovery strategy active! 🚀",
                f"🔄 Recovery mode ON! \nMultiplier: {multiplier}x\nAmount: {suggested_amount}\nYe strategy kabhi fail nahi hoti! 💪",
                f"⚡ Comeback time! \n{multiplier}x multiplier ready!\nAmount: {suggested_amount}\nJaldi recover hoga! 🎯"
            ]
            
            encouragement = random.choice(encouragement_messages)
            final_message = self.add_promotional_message(encouragement)
            
            await self.client.send_message(self.target_group_id, final_message)
            
        except Exception as e:
            logger.error(f"Error sending loss encouragement: {e}")

    async def reconnect(self):
        """Reconnect logic for session management"""
        max_retries = 3
        retry_count = 0
        
        while retry_count < max_retries:
            try:
                logger.info(f"Attempting to reconnect... (attempt {retry_count + 1}/{max_retries})")
                if self.client.is_connected():
                    await self.client.disconnect()
                await asyncio.sleep(5)
                
                # Reconnect without re-registering handlers
                await self.client.start()
                
                # Verify connection
                me = await self.client.get_me()
                logger.info(f"Reconnection successful as: {getattr(me, 'username', None) or getattr(me, 'first_name', 'Unknown')}")
                
                # Resume monitoring
                await self.client.run_until_disconnected()
                break
                
            except Exception as e:
                retry_count += 1
                logger.error(f"Reconnection attempt {retry_count} failed: {e}")
                if retry_count < max_retries:
                    await asyncio.sleep(30)
                else:
                    logger.error("Max reconnection attempts reached. Exiting.")
                    break

    async def safe_shutdown(self):
        """Safe shutdown of the userbot"""
        try:
            logger.info("Shutting down userbot safely...")
            if self.client.is_connected():
                await self.client.disconnect()
        except Exception as e:
            logger.error(f"Error during shutdown: {e}")

async def main():
    """Main function to run the userbot"""
    userbot = TelegramUserbot()
    
    try:
        await userbot.start()
    except KeyboardInterrupt:
        logger.info("Received shutdown signal")
        await userbot.safe_shutdown()
    except Exception as e:
        logger.error(f"Unexpected error: {e}")
        await userbot.reconnect()

if __name__ == "__main__":
    asyncio.run(main())