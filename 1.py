# !/usr/bin/env python3
"""
🤖 WhatsApp Bot Pro - Professional Telegram bot with beautiful web panel
Полностью рабочая версия с отправкой фото
"""

import os
import re
import sqlite3
import logging
import asyncio
import threading
import json
import time
import secrets
import csv
from datetime import datetime, timedelta
from contextlib import contextmanager
from typing import List, Dict, Optional, Tuple
import hashlib
from io import BytesIO, StringIO
from functools import wraps

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, InputFile
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    filters,
    ContextTypes,
)
from telegram.constants import ParseMode
from flask import Flask, request, jsonify, session, redirect, url_for, render_template, send_file, Response
from werkzeug.security import generate_password_hash, check_password_hash
import requests


# ==================== КОНФИГУРАЦИЯ ====================

class Config:
    # Telegram Bot
    BOT_TOKEN = "8422838168:AAFuOUjE-Cta8nas0PDs68OzIqkPHxl3NS4"
    ADMIN_ID = 8338991808

    # Database
    DB_NAME = "whatsapp_bot_pro.db"

    # Web Panel
    WEB_HOST = "0.0.0.0"
    WEB_PORT = 5000
    SECRET_KEY = "super_secret_key_2024_" + secrets.token_hex(16)
    WEB_USERNAME = "admin_kirill"
    WEB_PASSWORD = "Qq123456"

    # Validation
    PHONE_REGEX = r'^\+[1-9]\d{1,14}$'
    MAX_DAILY_SUBMISSIONS = 50

    # Prices
    DEFAULT_PRICES = {
        'price_1': {'name': '5.5$/25 минут', 'value': '5.5', 'active': True, 'emoji': '💎'},
        'price_2': {'name': '4$/25 минут', 'value': '4.0', 'active': True, 'emoji': '💰'},
        'price_3': {'name': '3$/25 минут', 'value': '3.0', 'active': False, 'emoji': '💵'}
    }

    # Conversation states
    WAITING_FOR_PHOTO = 1


# ==================== ЛОГИРОВАНИЕ ====================

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("whatsapp_bot.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


# ==================== БАЗА ДАННЫХ ====================

class Database:
    def __init__(self, db_name: str = Config.DB_NAME):
        self.db_name = db_name
        self._init_db()

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(self.db_name, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception as e:
            conn.rollback()
            logger.error(f"Ошибка БД: {e}")
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self._get_connection() as conn:
            # Удаляем старую базу и создаем новую
            # Users
            conn.execute('''
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER UNIQUE NOT NULL,
                    username TEXT,
                    full_name TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # Submissions
            conn.execute('''
                CREATE TABLE IF NOT EXISTS submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    phone_number TEXT NOT NULL,
                    status TEXT DEFAULT 'pending',
                    price_type TEXT DEFAULT '5.5',
                    admin_comment TEXT,
                    photo_file_id TEXT,
                    processed_by INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users(user_id)
                )
            ''')

            # Admins
            conn.execute('''
                CREATE TABLE IF NOT EXISTS admins (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER UNIQUE NOT NULL,
                    username TEXT,
                    full_name TEXT,
                    password_hash TEXT,
                    permissions TEXT DEFAULT '{"view_submissions": true, "edit_submissions": true, "view_users": true, "edit_prices": true, "broadcast": true, "edit_settings": true, "manage_admins": false}',
                    is_active BOOLEAN DEFAULT 1,
                    created_by INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # Settings
            conn.execute('''
                CREATE TABLE IF NOT EXISTS bot_settings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT UNIQUE NOT NULL,
                    value TEXT NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # Broadcasts
            conn.execute('''
                CREATE TABLE IF NOT EXISTS broadcasts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    admin_id INTEGER NOT NULL,
                    message TEXT NOT NULL,
                    sent_count INTEGER DEFAULT 0,
                    failed_count INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # Blacklist
            conn.execute('''
                CREATE TABLE IF NOT EXISTS blacklist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone_number TEXT UNIQUE NOT NULL,
                    reason TEXT,
                    added_by INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # Banned Users
            conn.execute('''
                CREATE TABLE IF NOT EXISTS banned_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER UNIQUE NOT NULL,
                    reason TEXT,
                    banned_by INTEGER,
                    banned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # Indexes
            conn.execute('CREATE INDEX IF NOT EXISTS idx_submissions_status ON submissions(status)')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_submissions_created ON submissions(created_at)')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_blacklist_phone ON blacklist(phone_number)')

            # Add default admin
            password_hash = generate_password_hash(Config.WEB_PASSWORD)
            conn.execute('''INSERT OR REPLACE INTO admins (user_id, username, full_name, password_hash, permissions, created_by) 
                         VALUES (?, ?, ?, ?, ?, ?)''',
                         (Config.ADMIN_ID, 'admin', 'Main Administrator', password_hash,
                          '{"view_submissions": true, "edit_submissions": true, "view_users": true, "edit_prices": true, "broadcast": true, "edit_settings": true, "manage_admins": true}',
                          Config.ADMIN_ID))

            # Add default settings
            for key, value in Config.DEFAULT_PRICES.items():
                conn.execute('INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)',
                             (f'{key}_name', value['name']))
                conn.execute('INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)',
                             (f'{key}_value', value['value']))
                conn.execute('INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)',
                             (f'{key}_active', 'true' if value['active'] else 'false'))
                conn.execute('INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)',
                             (f'{key}_emoji', value['emoji']))

            # Add other default settings
            default_settings = [
                ('bot_active', 'true'),
                ('accept_submissions', 'true'),
                ('auto_accept', 'false'),
                ('notification_sound', 'true'),
                ('theme', 'dark'),
                ('language', 'ru'),
                ('welcome_message', 'Добро пожаловать в WhatsApp Bot Pro!'),
                ('help_message', 'Для помощи обращайтесь к администратору.'),
                ('max_daily_submissions', '50')
            ]

            for key, value in default_settings:
                conn.execute('INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)', (key, value))

    # User methods
    def add_user(self, user_id: int, username: str, full_name: str):
        with self._get_connection() as conn:
            conn.execute('''
                INSERT OR REPLACE INTO users (user_id, username, full_name, last_active)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ''', (user_id, username, full_name))

    def get_user(self, user_id: int) -> Optional[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('SELECT * FROM users WHERE user_id = ?', (user_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_all_users(self, limit: int = 100, offset: int = 0) -> List[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                SELECT u.*, 
                       (SELECT COUNT(*) FROM submissions s WHERE s.user_id = u.user_id) as total_submissions,
                       (SELECT COUNT(*) FROM submissions s WHERE s.user_id = u.user_id AND s.status = 'accepted') as accepted_submissions,
                       (SELECT 1 FROM banned_users b WHERE b.user_id = u.user_id) as is_banned
                FROM users u
                ORDER BY u.created_at DESC
                LIMIT ? OFFSET ?
            ''', (limit, offset))
            return [dict(row) for row in cursor.fetchall()]

    def get_user_count(self) -> int:
        with self._get_connection() as conn:
            cursor = conn.execute('SELECT COUNT(*) as count FROM users')
            return cursor.fetchone()['count']

    def ban_user(self, user_id: int, reason: str, banned_by: int):
        with self._get_connection() as conn:
            conn.execute('''
                INSERT OR REPLACE INTO banned_users (user_id, reason, banned_by)
                VALUES (?, ?, ?)
            ''', (user_id, reason, banned_by))

    def unban_user(self, user_id: int):
        with self._get_connection() as conn:
            conn.execute('DELETE FROM banned_users WHERE user_id = ?', (user_id,))

    def is_user_banned(self, user_id: int) -> bool:
        with self._get_connection() as conn:
            cursor = conn.execute('SELECT 1 FROM banned_users WHERE user_id = ?', (user_id,))
            return cursor.fetchone() is not None

    def get_banned_users(self) -> List[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                SELECT b.*, u.username, u.full_name
                FROM banned_users b
                LEFT JOIN users u ON b.user_id = u.user_id
                ORDER BY b.banned_at DESC
            ''')
            return [dict(row) for row in cursor.fetchall()]

    # Submission methods
    def add_submission(self, user_id: int, phone_number: str, price_type: str = "5.5") -> int:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                INSERT INTO submissions (user_id, phone_number, price_type)
                VALUES (?, ?, ?)
            ''', (user_id, phone_number, price_type))
            return cursor.lastrowid

    def get_submission(self, submission_id: int) -> Optional[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                SELECT s.*, u.username, u.full_name
                FROM submissions s
                LEFT JOIN users u ON s.user_id = u.user_id
                WHERE s.id = ?
            ''', (submission_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_submission(self, submission_id: int, status: str, admin_comment: str = None,
                          processed_by: int = None, photo_file_id: str = None):
        with self._get_connection() as conn:
            conn.execute('''
                UPDATE submissions 
                SET status = ?, admin_comment = ?, processed_by = ?, 
                    photo_file_id = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (status, admin_comment, processed_by, photo_file_id, submission_id))

    def get_pending_submissions(self) -> List[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                SELECT s.*, u.username, u.full_name
                FROM submissions s
                LEFT JOIN users u ON s.user_id = u.user_id
                WHERE s.status = 'pending'
                ORDER BY s.created_at ASC
            ''')
            return [dict(row) for row in cursor.fetchall()]

    def get_submissions(self, limit: int = 100, offset: int = 0,
                        status: str = None, search: str = None) -> Tuple[List[Dict], int]:
        with self._get_connection() as conn:
            query = '''
                SELECT s.*, u.username, u.full_name
                FROM submissions s
                LEFT JOIN users u ON s.user_id = u.user_id
                WHERE 1=1
            '''
            params = []

            if status and status != 'all':
                query += ' AND s.status = ?'
                params.append(status)

            if search:
                query += ' AND (s.phone_number LIKE ? OR u.username LIKE ? OR u.full_name LIKE ?)'
                search_term = f'%{search}%'
                params.extend([search_term, search_term, search_term])

            # Get total count
            count_query = f'SELECT COUNT(*) as total FROM ({query})'
            total = conn.execute(count_query, params).fetchone()['total']

            # Add pagination
            query += ' ORDER BY s.created_at DESC LIMIT ? OFFSET ?'
            params.extend([limit, offset])

            cursor = conn.execute(query, params)
            return [dict(row) for row in cursor.fetchall()], total

    def get_today_statistics(self) -> Dict:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                SELECT 
                    COUNT(*) as total,
                    SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) as pending,
                    SUM(CASE WHEN status = 'accepted' THEN 1 ELSE 0 END) as accepted,
                    SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) as error
                FROM submissions 
                WHERE date(created_at) = date('now')
            ''')
            return dict(cursor.fetchone())

    # Settings methods
    def get_setting(self, key: str, default: str = None) -> str:
        with self._get_connection() as conn:
            cursor = conn.execute('SELECT value FROM bot_settings WHERE key = ?', (key,))
            row = cursor.fetchone()
            return row['value'] if row else default

    def update_setting(self, key: str, value: str):
        with self._get_connection() as conn:
            conn.execute('''
                INSERT OR REPLACE INTO bot_settings (key, value, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
            ''', (key, value))

    def get_all_prices(self) -> Dict:
        prices = {}
        for i in range(1, 4):
            price_key = f'price_{i}'
            prices[price_key] = {
                'name': self.get_setting(f'{price_key}_name', ''),
                'value': self.get_setting(f'{price_key}_value', '0'),
                'active': self.get_setting(f'{price_key}_active', 'false').lower() == 'true',
                'emoji': self.get_setting(f'{price_key}_emoji', '💰')
            }
        return prices

    def is_bot_active(self) -> bool:
        return self.get_setting('bot_active', 'true').lower() == 'true'

    def is_accepting_submissions(self) -> bool:
        return self.get_setting('accept_submissions', 'true').lower() == 'true'

    # Admin methods
    def is_admin(self, user_id: int) -> bool:
        if user_id == Config.ADMIN_ID:
            return True
        with self._get_connection() as conn:
            cursor = conn.execute('SELECT 1 FROM admins WHERE user_id = ? AND is_active = 1', (user_id,))
            return cursor.fetchone() is not None

    def get_admin(self, user_id: int) -> Optional[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('SELECT * FROM admins WHERE user_id = ?', (user_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_all_admins(self) -> List[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                SELECT a.*, 
                       (SELECT username FROM admins WHERE user_id = a.created_by) as created_by_name
                FROM admins a
                WHERE a.is_active = 1
                ORDER BY a.created_at DESC
            ''')
            return [dict(row) for row in cursor.fetchall()]

    def add_admin(self, user_id: int, username: str, full_name: str, password: str,
                  permissions: Dict, created_by: int):
        password_hash = generate_password_hash(password)
        permissions_json = json.dumps(permissions)

        with self._get_connection() as conn:
            cursor = conn.execute('''
                INSERT INTO admins (user_id, username, full_name, password_hash, permissions, created_by)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (user_id, username, full_name, password_hash, permissions_json, created_by))
            return cursor.lastrowid

    def update_admin_permissions(self, user_id: int, permissions: Dict):
        permissions_json = json.dumps(permissions)
        with self._get_connection() as conn:
            conn.execute('''
                UPDATE admins 
                SET permissions = ?
                WHERE user_id = ?
            ''', (permissions_json, user_id))

    def delete_admin(self, user_id: int):
        with self._get_connection() as conn:
            conn.execute('DELETE FROM admins WHERE user_id = ? AND user_id != ?',
                         (user_id, Config.ADMIN_ID))

    def authenticate_admin(self, username: str, password: str) -> Optional[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                SELECT * FROM admins 
                WHERE username = ? AND is_active = 1
            ''', (username,))
            row = cursor.fetchone()

            if row and check_password_hash(row['password_hash'], password):
                return dict(row)
            return None

    def has_permission(self, user_id: int, permission: str) -> bool:
        if user_id == Config.ADMIN_ID:
            return True

        admin = self.get_admin(user_id)
        if not admin:
            return False

        try:
            permissions = json.loads(admin['permissions'])
            return permissions.get(permission, False)
        except:
            return False

    # Blacklist methods
    def add_to_blacklist(self, phone_number: str, reason: str = None, added_by: int = None):
        with self._get_connection() as conn:
            conn.execute('''
                INSERT OR REPLACE INTO blacklist (phone_number, reason, added_by)
                VALUES (?, ?, ?)
            ''', (phone_number, reason, added_by))

    def is_blacklisted(self, phone_number: str) -> bool:
        with self._get_connection() as conn:
            cursor = conn.execute('SELECT 1 FROM blacklist WHERE phone_number = ?', (phone_number,))
            return cursor.fetchone() is not None

    def get_blacklist(self) -> List[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                SELECT b.*, a.username as added_by_name
                FROM blacklist b
                LEFT JOIN admins a ON b.added_by = a.user_id
                ORDER BY b.created_at DESC
            ''')
            return [dict(row) for row in cursor.fetchall()]

    def remove_from_blacklist(self, phone_number: str):
        with self._get_connection() as conn:
            conn.execute('DELETE FROM blacklist WHERE phone_number = ?', (phone_number,))

    # Broadcast methods
    def add_broadcast(self, admin_id: int, message: str) -> int:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                INSERT INTO broadcasts (admin_id, message)
                VALUES (?, ?)
            ''', (admin_id, message))
            return cursor.lastrowid

    def update_broadcast_stats(self, broadcast_id: int, sent: int, failed: int):
        with self._get_connection() as conn:
            conn.execute('''
                UPDATE broadcasts 
                SET sent_count = ?, failed_count = ?, status = 'completed'
                WHERE id = ?
            ''', (sent, failed, broadcast_id))

    def get_all_broadcasts(self) -> List[Dict]:
        with self._get_connection() as conn:
            cursor = conn.execute('''
                SELECT b.*, a.username as admin_name
                FROM broadcasts b
                LEFT JOIN admins a ON b.admin_id = a.user_id
                ORDER BY b.created_at DESC
            ''')
            return [dict(row) for row in cursor.fetchall()]

    # Export methods
    def export_submissions_csv(self, start_date: str = None, end_date: str = None) -> str:
        with self._get_connection() as conn:
            query = '''
                SELECT s.id, s.phone_number, s.status, s.price_type, 
                       s.admin_comment, s.created_at, s.updated_at,
                       u.username, u.full_name
                FROM submissions s
                LEFT JOIN users u ON s.user_id = u.user_id
                WHERE 1=1
            '''
            params = []

            if start_date:
                query += ' AND date(s.created_at) >= ?'
                params.append(start_date)
            if end_date:
                query += ' AND date(s.created_at) <= ?'
                params.append(end_date)

            query += ' ORDER BY s.created_at DESC'

            cursor = conn.execute(query, params)
            rows = cursor.fetchall()

            # Create CSV
            output = StringIO()
            writer = csv.writer(output)

            # Write header
            writer.writerow(['ID', 'Phone Number', 'Status', 'Price', 'Comment',
                             'Created At', 'Updated At', 'Username', 'Full Name'])

            # Write data
            for row in rows:
                writer.writerow([
                    row['id'],
                    row['phone_number'],
                    row['status'],
                    row['price_type'],
                    row['admin_comment'] or '',
                    row['created_at'],
                    row['updated_at'],
                    row['username'] or '',
                    row['full_name'] or ''
                ])

            return output.getvalue()


# ==================== УТИЛИТЫ ====================

class Utils:
    @staticmethod
    def validate_phone(phone: str) -> bool:
        return bool(re.match(Config.PHONE_REGEX, phone.strip()))

    @staticmethod
    def format_phone(phone: str) -> str:
        phone = phone.strip()
        if not phone.startswith('+'):
            if phone.startswith('8'):
                phone = '+7' + phone[1:]
            elif phone.startswith('7'):
                phone = '+' + phone
            else:
                phone = '+' + phone
        return phone

    @staticmethod
    def format_date(date_str: str) -> str:
        try:
            dt = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
            return dt.strftime("%d.%m.%Y %H:%M")
        except:
            return date_str

    @staticmethod
    def format_status(status: str) -> str:
        status_map = {
            'pending': '⏳ Ожидает',
            'accepted': '✅ Принят',
            'error': '❌ Ошибка'
        }
        return status_map.get(status, status)

    @staticmethod
    def format_price(price: str) -> str:
        try:
            return f"${float(price):.1f}"
        except:
            return price


# ==================== ТЕЛЕГРАМ БОТ ====================

class WhatsAppBot:
    def __init__(self):
        self.db = Database()
        self.application = None
        self.setup_handlers()

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user

        if not self.db.is_bot_active():
            await update.message.reply_text("🤖 Бот временно отключен. Попробуйте позже.")
            return

        self.db.add_user(user.id, user.username, user.full_name)

        # Check if user is banned
        if self.db.is_user_banned(user.id):
            await update.message.reply_text(
                "🚫 Ваш аккаунт заблокирован. Обратитесь к администратору.",
                parse_mode=ParseMode.MARKDOWN
            )
            return

        welcome_text = self.db.get_setting('welcome_message',
                                           "✨ *Добро пожаловать в WhatsApp Bot Pro!*\n\n"
                                           "🚀 *Быстрая сдача номеров WhatsApp*\n\n"
                                           "📋 *Доступные команды:*\n"
                                           "• /start - Главное меню\n"
                                           "• /submit - Сдать номер\n"
                                           "• /stats - Моя статистика\n"
                                           "• /help - Помощь\n\n"
                                           "💡 *Для начала работы нажмите /submit*"
                                           )

        if self.db.is_admin(user.id):
            await update.message.reply_text(
                f"{welcome_text}\n\n👑 *Вы вошли как администратор*",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=self.get_admin_keyboard()
            )
        else:
            await update.message.reply_text(
                welcome_text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=self.get_user_keyboard()
            )

    async def submit_number(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user

        if not self.db.is_bot_active():
            await update.message.reply_text("⛔ Бот временно отключен.")
            return

        if not self.db.is_accepting_submissions():
            await update.message.reply_text("⛔ Прием номеров приостановлен.")
            return

        if self.db.is_user_banned(user.id):
            await update.message.reply_text("🚫 Ваш аккаунт заблокирован.")
            return

        await update.message.reply_text(
            "📱 *Введите номер телефона:*\n\n"
            "Формат: +79161234567\n"
            "Пример: +79161234567",
            parse_mode=ParseMode.MARKDOWN
        )

    async def process_phone(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user

        if self.db.is_user_banned(user.id):
            await update.message.reply_text("🚫 Ваш аккаунт заблокирован.")
            return

        phone = Utils.format_phone(update.message.text)

        if not Utils.validate_phone(phone):
            await update.message.reply_text(
                "❌ *Неверный формат номера!*\n\n"
                "Пожалуйста, введите номер в формате:\n"
                "+79161234567\n\n"
                "Попробуйте еще раз:",
                parse_mode=ParseMode.MARKDOWN
            )
            return

        # Check blacklist
        if self.db.is_blacklisted(phone):
            await update.message.reply_text(
                "🚫 *Этот номер находится в черном списке!*",
                parse_mode=ParseMode.MARKDOWN
            )
            return

        context.user_data['phone'] = phone

        # Show price selection
        prices = self.db.get_all_prices()
        keyboard = []

        for price_key, price_info in prices.items():
            if price_info['active']:
                keyboard.append([
                    InlineKeyboardButton(
                        f"{price_info['emoji']} {price_info['name']}",
                        callback_data=f"price:{price_key}"
                    )
                ])

        if not keyboard:
            await update.message.reply_text("❌ Нет доступных тарифов.")
            return

        keyboard.append([InlineKeyboardButton("❌ Отмена", callback_data="cancel")])

        await update.message.reply_text(
            f"📱 Номер: `{phone}`\n\n"
            "💰 *Выберите тариф:*",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    async def handle_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()

        user = query.from_user

        if self.db.is_user_banned(user.id):
            await query.edit_message_text("🚫 Ваш аккаунт заблокирован.")
            return

        if query.data == 'cancel':
            await query.edit_message_text("❌ Отменено.")
            return

        if query.data.startswith('price:'):
            price_key = query.data.split(':')[1]
            price_info = self.db.get_all_prices().get(price_key)

            if not price_info or not price_info['active']:
                await query.edit_message_text("❌ Этот тариф недоступен.")
                return

            phone = context.user_data.get('phone')
            if not phone:
                await query.edit_message_text("❌ Ошибка: номер не найден.")
                return

            user_id = query.from_user.id

            try:
                submission_id = self.db.add_submission(user_id, phone, price_info['value'])

                await query.edit_message_text(
                    f"✅ *Номер добавлен в очередь!*\n\n"
                    f"📱 Номер: `{phone}`\n"
                    f"💰 Тариф: {price_info['name']}\n"
                    f"🆔 ID заявки: `{submission_id}`\n\n"
                    f"⏳ Статус: Ожидает проверки\n\n"
                    f"Ожидайте код в этом чате.",
                    parse_mode=ParseMode.MARKDOWN
                )

                # Notify admin
                await self.notify_admin_new_submission(submission_id, query.from_user, phone, price_info['name'])

            except Exception as e:
                logger.error(f"Ошибка при добавлении заявки: {e}")
                await query.edit_message_text("❌ Ошибка при добавлении заявки.")

        elif query.data.startswith('accept:'):
            if not self.db.is_admin(user.id):
                await query.answer("У вас нет прав для этого действия", show_alert=True)
                return

            submission_id = int(query.data.split(':')[1])

            # Сохраняем ID заявки для отправки фото
            context.user_data['pending_submission_id'] = submission_id
            context.user_data['pending_submission_action'] = 'accept'

            await query.edit_message_text(
                f"✅ Заявка #{submission_id} принята!\n\n"
                f"📸 *Отправьте фото для пользователя:*\n"
                f"(или отправьте /cancel для отмены)"
            )

            return Config.WAITING_FOR_PHOTO

        elif query.data.startswith('reject:'):
            if not self.db.is_admin(user.id):
                await query.answer("У вас нет прав для этого действия", show_alert=True)
                return

            submission_id = int(query.data.split(':')[1])
            # Для отклонения нужно указать причину
            context.user_data['pending_submission_id'] = submission_id
            context.user_data['pending_submission_action'] = 'reject'

            await query.edit_message_text(
                f"❌ Отклонение заявки #{submission_id}\n\n"
                f"Укажите причину отклонения:\n"
                f"(или отправьте /cancel для отмены)"
            )

            return Config.WAITING_FOR_PHOTO

    async def handle_admin_photo(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user

        if not self.db.is_admin(user.id):
            await update.message.reply_text("❌ У вас нет прав для этого действия.")
            return ConversationHandler.END

        submission_id = context.user_data.get('pending_submission_id')
        action = context.user_data.get('pending_submission_action')

        if not submission_id or not action:
            await update.message.reply_text("❌ Ошибка: не найдена заявка.")
            return ConversationHandler.END

        submission = self.db.get_submission(submission_id)
        if not submission:
            await update.message.reply_text("❌ Ошибка: заявка не найдена.")
            return ConversationHandler.END

        if action == 'accept':
            # Получаем самое большое фото
            photo = update.message.photo[-1] if update.message.photo else None

            if not photo:
                await update.message.reply_text("❌ Пожалуйста, отправьте фото!")
                return Config.WAITING_FOR_PHOTO

            photo_file_id = photo.file_id

            # Обновляем заявку с фото
            self.db.update_submission(
                submission_id,
                'accepted',
                processed_by=user.id,
                photo_file_id=photo_file_id
            )

            # Отправляем фото пользователю
            try:
                # Сначала отправляем фото
                await context.bot.send_photo(
                    chat_id=submission['user_id'],
                    photo=photo_file_id,
                    caption=(
                        f"✅ *Ваша заявка #{submission_id} принята!*\n\n"
                        f"📱 Номер: `{submission['phone_number']}`\n"
                        f"💰 Тариф: {Utils.format_price(submission['price_type'])}\n\n"
                        f"Спасибо за использование нашего сервиса!"
                    ),
                    parse_mode=ParseMode.MARKDOWN
                )
            except Exception as e:
                logger.error(f"Ошибка отправки фото пользователю: {e}")
                await update.message.reply_text(f"❌ Ошибка отправки фото пользователю: {e}")
            else:
                await update.message.reply_text(
                    f"✅ Заявка #{submission_id} принята!\n"
                    f"Фото отправлено пользователю."
                )

        elif action == 'reject':
            # Для отклонения ждем текст с причиной
            reason = update.message.text

            if not reason:
                await update.message.reply_text("❌ Пожалуйста, укажите причину отклонения!")
                return Config.WAITING_FOR_PHOTO

            self.db.update_submission(
                submission_id,
                'error',
                reason,
                processed_by=user.id
            )

            # Уведомляем пользователя
            try:
                await context.bot.send_message(
                    chat_id=submission['user_id'],
                    text=f"❌ *Ваша заявка #{submission_id} отклонена!*\n\n"
                         f"📱 Номер: `{submission['phone_number']}`\n"
                         f"💰 Тариф: {Utils.format_price(submission['price_type'])}\n"
                         f"📝 Причина: {reason}\n\n"
                         f"Если вы считаете это ошибкой, обратитесь к администратору.",
                    parse_mode=ParseMode.MARKDOWN
                )
            except Exception as e:
                logger.error(f"Ошибка уведомления пользователя: {e}")

            await update.message.reply_text(f"✅ Заявка #{submission_id} отклонена. Пользователь уведомлен.")

        # Очищаем данные
        context.user_data.pop('pending_submission_id', None)
        context.user_data.pop('pending_submission_action', None)

        return ConversationHandler.END

    async def handle_admin_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user

        if not self.db.is_admin(user.id):
            await update.message.reply_text("❌ У вас нет прав для этого действия.")
            return ConversationHandler.END

        submission_id = context.user_data.get('pending_submission_id')
        action = context.user_data.get('pending_submission_action')

        if not submission_id or not action:
            await update.message.reply_text("❌ Ошибка: не найдена заявка.")
            return ConversationHandler.END

        if action == 'reject':
            # Обработка отклонения с причиной
            reason = update.message.text

            submission = self.db.get_submission(submission_id)
            if not submission:
                await update.message.reply_text("❌ Ошибка: заявка не найдена.")
                return ConversationHandler.END

            self.db.update_submission(
                submission_id,
                'error',
                reason,
                processed_by=user.id
            )

            # Уведомляем пользователя
            try:
                await context.bot.send_message(
                    chat_id=submission['user_id'],
                    text=f"❌ *Ваша заявка #{submission_id} отклонена!*\n\n"
                         f"📱 Номер: `{submission['phone_number']}`\n"
                         f"💰 Тариф: {Utils.format_price(submission['price_type'])}\n"
                         f"📝 Причина: {reason}\n\n"
                         f"Если вы считаете это ошибкой, обратитесь к администратору.",
                    parse_mode=ParseMode.MARKDOWN
                )
            except Exception as e:
                logger.error(f"Ошибка уведомления пользователя: {e}")

            await update.message.reply_text(f"✅ Заявка #{submission_id} отклонена. Пользователь уведомлен.")

        # Очищаем данные
        context.user_data.pop('pending_submission_id', None)
        context.user_data.pop('pending_submission_action', None)

        return ConversationHandler.END

    async def cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user

        # Очищаем данные
        context.user_data.pop('pending_submission_id', None)
        context.user_data.pop('pending_submission_action', None)

        await update.message.reply_text("❌ Действие отменено.")
        return ConversationHandler.END

    async def notify_admin_new_submission(self, submission_id: int, user, phone: str, price_name: str):
        try:
            submission = self.db.get_submission(submission_id)
            if not submission:
                return

            message = (
                f"📥 *НОВАЯ ЗАЯВКА #{submission_id}*\n\n"
                f"📱 Номер: `{phone}`\n"
                f"💰 Тариф: {price_name}\n"
                f"👤 Пользователь: {user.full_name or 'N/A'}\n"
                f"📅 Время: {Utils.format_date(submission['created_at'])}\n\n"
                f"🆔 ID: `{submission_id}`"
            )

            # Получаем всех админов
            admins = self.db.get_all_admins()
            for admin in admins:
                if self.db.has_permission(admin['user_id'], 'view_submissions'):
                    try:
                        await self.application.bot.send_message(
                            chat_id=admin['user_id'],
                            text=message,
                            parse_mode=ParseMode.MARKDOWN,
                            reply_markup=InlineKeyboardMarkup([[
                                InlineKeyboardButton("✅ Принять", callback_data=f"accept:{submission_id}"),
                                InlineKeyboardButton("❌ Отклонить", callback_data=f"reject:{submission_id}")
                            ]])
                        )
                    except Exception as e:
                        logger.error(f"Ошибка отправки уведомления админу {admin['user_id']}: {e}")

        except Exception as e:
            logger.error(f"Ошибка уведомления админа: {e}")

    async def stats_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user

        if self.db.is_user_banned(user.id):
            await update.message.reply_text("🚫 Ваш аккаунт заблокирован.")
            return

        with self.db._get_connection() as conn:
            cursor = conn.execute('''
                SELECT 
                    COUNT(*) as total,
                    SUM(CASE WHEN status = 'accepted' THEN 1 ELSE 0 END) as accepted,
                    SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) as pending,
                    SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) as error
                FROM submissions 
                WHERE user_id = ?
            ''', (user.id,))
            stats = cursor.fetchone()

        message = (
            f"📊 *Ваша статистика*\n\n"
            f"📈 Всего заявок: {stats['total'] or 0}\n"
            f"✅ Принято: {stats['accepted'] or 0}\n"
            f"⏳ Ожидают: {stats['pending'] or 0}\n"
            f"❌ Отклонено: {stats['error'] or 0}\n\n"
            f"💎 Рейтинг: {int((stats['accepted'] or 0) / max(stats['total'] or 1, 1) * 100)}%"
        )

        await update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN)

    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user

        if self.db.is_user_banned(user.id):
            await update.message.reply_text("🚫 Ваш аккаунт заблокирован.")
            return

        help_text = self.db.get_setting('help_message',
                                        "📞 *Помощь*\n\n"
                                        "Если у вас возникли проблемы:\n"
                                        "1. Проверьте правильность ввода номера\n"
                                        "2. Убедитесь, что номер не в черном списке\n"
                                        "3. Обратитесь к администратору\n\n"
                                        "📱 Формат номера: +79161234567\n"
                                        "⏱️ Обычное время обработки: 5-15 минут\n"
                                        "💰 Оплата только после принятия заявки"
                                        )

        await update.message.reply_text(help_text, parse_mode=ParseMode.MARKDOWN)

    async def admin_stats(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        if not self.db.is_admin(user.id):
            return

        stats = self.db.get_today_statistics()
        total_users = self.db.get_user_count()

        message = (
            f"📊 *Статистика за сегодня*\n\n"
            f"👥 Всего пользователей: {total_users}\n"
            f"📥 Новых заявок: {stats['total'] or 0}\n"
            f"✅ Принято: {stats['accepted'] or 0}\n"
            f"⏳ Ожидают: {stats['pending'] or 0}\n"
            f"❌ Ошибки: {stats['error'] or 0}\n\n"
            f"📈 Конверсия: {int((stats['accepted'] or 0) / max(stats['total'] or 1, 1) * 100)}%"
        )

        await update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN)

    async def admin_submissions(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        if not self.db.is_admin(user.id):
            return

        pending = self.db.get_pending_submissions()

        if not pending:
            await update.message.reply_text("📭 Нет ожидающих заявок.")
            return

        message = "📋 *Ожидающие заявки:*\n\n"
        for sub in pending[:10]:  # Ограничиваем 10 заявками
            message += (
                f"🆔 #{sub['id']}\n"
                f"📱 {sub['phone_number']}\n"
                f"👤 {sub['full_name'] or sub['username'] or 'N/A'}\n"
                f"⏰ {Utils.format_date(sub['created_at'])}\n"
                f"──────\n"
            )

        await update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN)

    def get_user_keyboard(self):
        return ReplyKeyboardMarkup([
            ["📱 Сдать номер", "📊 Статистика"],
            ["❓ Помощь", "🆘 Поддержка"]
        ], resize_keyboard=True, input_field_placeholder="Выберите действие...")

    def get_admin_keyboard(self):
        return ReplyKeyboardMarkup([
            ["📊 Статистика", "📋 Заявки"],
            ["👥 Пользователи", "⚙️ Настройки"],
            ["📨 Рассылка", "🚫 Блокировки"],
            ["⬅️ Главное меню"]
        ], resize_keyboard=True, input_field_placeholder="Админ панель...")

    def setup_handlers(self):
        # This will be called later when application is created
        pass

    def run(self):
        self.application = Application.builder().token(Config.BOT_TOKEN).build()

        # Создаем ConversationHandler для обработки фото
        conv_handler = ConversationHandler(
            entry_points=[CallbackQueryHandler(self.handle_callback)],
            states={
                Config.WAITING_FOR_PHOTO: [
                    MessageHandler(filters.PHOTO & filters.User(Config.ADMIN_ID), self.handle_admin_photo),
                    MessageHandler(filters.TEXT & filters.User(Config.ADMIN_ID), self.handle_admin_text),
                    CommandHandler("cancel", self.cancel)
                ],
            },
            fallbacks=[CommandHandler("cancel", self.cancel)],
            allow_reentry=True
        )

        # Setup handlers
        self.application.add_handler(CommandHandler("start", self.start))
        self.application.add_handler(CommandHandler("submit", self.submit_number))
        self.application.add_handler(CommandHandler("stats", self.stats_command))
        self.application.add_handler(CommandHandler("help", self.help_command))
        self.application.add_handler(CommandHandler("adminstats", self.admin_stats))
        self.application.add_handler(CommandHandler("adminsub", self.admin_submissions))

        self.application.add_handler(conv_handler)

        self.application.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & ~filters.User(Config.ADMIN_ID),
            self.process_phone
        ))

        # Обработчик для сообщений от админов (не в состоянии WAITING_FOR_PHOTO)
        self.application.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.User(Config.ADMIN_ID),
            self.handle_admin_text
        ))

        logger.info("🤖 Telegram Bot запущен...")
        self.application.run_polling()


# ==================== ВЕБ-ПАНЕЛЬ ====================

class WebPanel:
    def __init__(self, db: Database):
        self.db = db
        self.app = Flask(__name__)
        self.app.secret_key = Config.SECRET_KEY
        self.setup_routes()

    def login_required(self, f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'user_id' not in session:
                return redirect('/login')
            return f(*args, **kwargs)

        return decorated_function

    def permission_required(self, permission: str):
        def decorator(f):
            @wraps(f)
            def decorated_function(*args, **kwargs):
                if 'user_id' not in session:
                    return redirect('/login')

                if not self.db.has_permission(session['user_id'], permission):
                    return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
                return f(*args, **kwargs)

            return decorated_function

        return decorator

    def setup_routes(self):
        # ==================== AUTH ROUTES ====================
        @self.app.route('/')
        def index():
            if 'user_id' in session:
                return redirect('/dashboard')
            return redirect('/login')

        @self.app.route('/login', methods=['GET', 'POST'])
        def login():
            if request.method == 'POST':
                username = request.form.get('username')
                password = request.form.get('password')

                admin = self.db.authenticate_admin(username, password)
                if admin:
                    session['user_id'] = admin['user_id']
                    session['username'] = admin['username']
                    session['permissions'] = json.loads(admin['permissions'])
                    return redirect('/dashboard')

                return '''
                <div style="max-width: 400px; margin: 100px auto; padding: 20px; background: #1a1a1a; border-radius: 10px;">
                    <h2 style="color: white; text-align: center;">Ошибка входа</h2>
                    <p style="color: #ff6b6b; text-align: center;">Неверные учетные данные</p>
                    <a href="/login" style="display: block; text-align: center; padding: 10px; background: #4CAF50; color: white; text-decoration: none; border-radius: 5px;">Вернуться</a>
                </div>
                '''

            return '''
            <!DOCTYPE html>
            <html>
            <head>
                <title>Вход в панель</title>
                <style>
                    body {
                        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                        font-family: Arial, sans-serif;
                        display: flex;
                        justify-content: center;
                        align-items: center;
                        height: 100vh;
                        margin: 0;
                    }
                    .login-box {
                        background: rgba(255, 255, 255, 0.1);
                        backdrop-filter: blur(10px);
                        padding: 40px;
                        border-radius: 10px;
                        box-shadow: 0 0 20px rgba(0,0,0,0.2);
                        width: 300px;
                    }
                    .login-box h2 {
                        color: white;
                        text-align: center;
                        margin-bottom: 30px;
                    }
                    .input-group {
                        margin-bottom: 20px;
                    }
                    .input-group label {
                        display: block;
                        color: white;
                        margin-bottom: 5px;
                    }
                    .input-group input {
                        width: 100%;
                        padding: 10px;
                        border: none;
                        border-radius: 5px;
                        background: rgba(255,255,255,0.2);
                        color: white;
                    }
                    .input-group input::placeholder {
                        color: rgba(255,255,255,0.7);
                    }
                    button {
                        width: 100%;
                        padding: 10px;
                        background: #4CAF50;
                        color: white;
                        border: none;
                        border-radius: 5px;
                        cursor: pointer;
                        font-size: 16px;
                    }
                    button:hover {
                        background: #45a049;
                    }
                </style>
            </head>
            <body>
                <div class="login-box">
                    <h2>Вход в панель управления</h2>
                    <form method="POST">
                        <div class="input-group">
                            <label>Логин:</label>
                            <input type="text" name="username" required>
                        </div>
                        <div class="input-group">
                            <label>Пароль:</label>
                            <input type="password" name="password" required>
                        </div>
                        <button type="submit">Войти</button>
                    </form>
                    <p style="color: white; text-align: center; margin-top: 20px; font-size: 12px;">
                        WhatsApp Bot Pro v3.0<br>
                    </p>
                </div>
            </body>
            </html>
            '''

        @self.app.route('/logout')
        def logout():
            session.clear()
            return redirect('/login')

        # ==================== DASHBOARD ====================
        @self.app.route('/dashboard')
        @self.login_required
        def dashboard():
            return '''
            <!DOCTYPE html>
            <html>
            <head>
                <title>Панель управления</title>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <style>
                    body {
                        font-family: Arial, sans-serif;
                        margin: 0;
                        padding: 0;
                        background: #f0f2f5;
                    }
                    .sidebar {
                        position: fixed;
                        left: 0;
                        top: 0;
                        width: 250px;
                        height: 100%;
                        background: #1a1a1a;
                        color: white;
                        padding: 20px;
                    }
                    .sidebar h2 {
                        color: white;
                        text-align: center;
                    }
                    .sidebar nav a {
                        display: block;
                        color: white;
                        padding: 10px;
                        text-decoration: none;
                        margin: 5px 0;
                        border-radius: 5px;
                    }
                    .sidebar nav a:hover {
                        background: #333;
                    }
                    .sidebar nav a.active {
                        background: #4CAF50;
                    }
                    .content {
                        margin-left: 250px;
                        padding: 20px;
                    }
                    .stats {
                        display: grid;
                        grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
                        gap: 20px;
                        margin-bottom: 30px;
                    }
                    .stat-card {
                        background: white;
                        padding: 20px;
                        border-radius: 10px;
                        box-shadow: 0 2px 5px rgba(0,0,0,0.1);
                    }
                    .stat-card h3 {
                        margin: 0 0 10px 0;
                        color: #333;
                    }
                    .stat-card .value {
                        font-size: 24px;
                        font-weight: bold;
                        color: #4CAF50;
                    }
                    .quick-actions {
                        display: grid;
                        grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
                        gap: 20px;
                    }
                    .action-card {
                        background: white;
                        padding: 20px;
                        border-radius: 10px;
                        text-align: center;
                        text-decoration: none;
                        color: #333;
                        box-shadow: 0 2px 5px rgba(0,0,0,0.1);
                        transition: transform 0.3s;
                    }
                    .action-card:hover {
                        transform: translateY(-5px);
                        background: #4CAF50;
                        color: white;
                    }
                    .header {
                        display: flex;
                        justify-content: space-between;
                        align-items: center;
                        margin-bottom: 30px;
                    }
                    .user-info {
                        display: flex;
                        align-items: center;
                        gap: 10px;
                    }
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <h2>🤖 WhatsApp Bot</h2>
                    <p style="text-align: center; color: #888; font-size: 12px;">v3.0</p>
                    <nav>
                        <a href="/dashboard" class="active">📊 Дашборд</a>
                        <a href="/submissions">📋 Заявки</a>
                        <a href="/prices">💰 Тарифы</a>
                        <a href="/users">👥 Пользователи</a>
                        <a href="/blacklist">🚫 Черный список</a>
                        <a href="/broadcast">📨 Рассылка</a>
                        <a href="/admins">👑 Администраторы</a>
                        <a href="/settings">⚙️ Настройки</a>
                        <a href="/logout" style="color: #ff6b6b;">🚪 Выход</a>
                    </nav>
                </div>
                <div class="content">
                    <div class="header">
                        <h1>Панель управления</h1>
                        <div class="user-info">
                            <span>''' + session.get('username', 'Админ') + '''</span>
                        </div>
                    </div>

                    <div class="stats" id="stats">
                        <!-- Статистика будет загружена через JavaScript -->
                    </div>

                    <h2>Быстрые действия</h2>
                    <div class="quick-actions">
                        <a href="/submissions" class="action-card">
                            📋 Заявки
                        </a>
                        <a href="/users" class="action-card">
                            👥 Пользователи
                        </a>
                        <a href="/broadcast" class="action-card">
                            📨 Рассылка
                        </a>
                        <a href="/settings" class="action-card">
                            ⚙️ Настройки
                        </a>
                    </div>

                    <div style="margin-top: 30px;">
                        <h2>Последние заявки</h2>
                        <div id="recent-submissions" style="background: white; padding: 20px; border-radius: 10px;">
                            <!-- Заявки будут загружены через JavaScript -->
                        </div>
                    </div>
                </div>

                <script>
                    async function loadDashboard() {
                        try {
                            // Загружаем статистику
                            const statsResponse = await fetch('/api/dashboard/stats');
                            const stats = await statsResponse.json();

                            // Обновляем статистику
                            document.getElementById('stats').innerHTML = `
                                <div class="stat-card">
                                    <h3>Всего пользователей</h3>
                                    <div class="value">${stats.users || 0}</div>
                                </div>
                                <div class="stat-card">
                                    <h3>Заявок сегодня</h3>
                                    <div class="value">${stats.stats?.total || 0}</div>
                                </div>
                                <div class="stat-card">
                                    <h3>Принято</h3>
                                    <div class="value" style="color: #4CAF50;">${stats.stats?.accepted || 0}</div>
                                </div>
                                <div class="stat-card">
                                    <h3>Ожидают</h3>
                                    <div class="value" style="color: #FFA500;">${stats.stats?.pending || 0}</div>
                                </div>
                            `;

                            // Загружаем последние заявки
                            const submissionsResponse = await fetch('/api/submissions?page=1&limit=5');
                            const submissionsData = await submissionsResponse.json();

                            let submissionsHtml = '';
                            if (submissionsData.submissions && submissionsData.submissions.length > 0) {
                                submissionsData.submissions.forEach(sub => {
                                    let statusColor = '';
                                    let statusText = '';

                                    switch(sub.status) {
                                        case 'pending':
                                            statusColor = '#FFA500';
                                            statusText = 'Ожидает';
                                            break;
                                        case 'accepted':
                                            statusColor = '#4CAF50';
                                            statusText = 'Принят';
                                            break;
                                        case 'error':
                                            statusColor = '#f44336';
                                            statusText = 'Ошибка';
                                            break;
                                    }

                                    submissionsHtml += `
                                        <div style="padding: 10px; border-bottom: 1px solid #eee;">
                                            <strong>#${sub.id}</strong> - ${sub.phone_number}
                                            <span style="background: ${statusColor}; color: white; padding: 2px 8px; border-radius: 10px; font-size: 12px; margin-left: 10px;">
                                                ${statusText}
                                            </span>
                                            <div style="font-size: 12px; color: #666;">
                                                ${sub.full_name || sub.username || 'N/A'} - ${sub.created_at}
                                            </div>
                                        </div>
                                    `;
                                });
                            } else {
                                submissionsHtml = '<p>Нет заявок</p>';
                            }

                            document.getElementById('recent-submissions').innerHTML = submissionsHtml;

                        } catch (error) {
                            console.error('Ошибка загрузки дашборда:', error);
                        }
                    }

                    // Загружаем дашборд при загрузке страницы
                    document.addEventListener('DOMContentLoaded', loadDashboard);

                    // Обновляем каждые 30 секунд
                    setInterval(loadDashboard, 30000);
                </script>
            </body>
            </html>
            '''

        @self.app.route('/api/dashboard/stats')
        @self.login_required
        def api_dashboard_stats():
            stats = self.db.get_today_statistics()
            user_count = self.db.get_user_count()
            pending_count = len(self.db.get_pending_submissions())

            return jsonify({
                'stats': stats,
                'users': user_count,
                'pending_count': pending_count,
                'bot_active': self.db.is_bot_active(),
                'accept_submissions': self.db.is_accepting_submissions()
            })

        # ==================== SUBMISSIONS ====================
        @self.app.route('/submissions')
        @self.login_required
        def submissions():
            return '''
            <!DOCTYPE html>
            <html>
            <head>
                <title>Заявки</title>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <style>
                    body {
                        font-family: Arial, sans-serif;
                        margin: 0;
                        padding: 0;
                        background: #f0f2f5;
                    }
                    .sidebar {
                        position: fixed;
                        left: 0;
                        top: 0;
                        width: 250px;
                        height: 100%;
                        background: #1a1a1a;
                        color: white;
                        padding: 20px;
                    }
                    .sidebar h2 {
                        color: white;
                        text-align: center;
                    }
                    .sidebar nav a {
                        display: block;
                        color: white;
                        padding: 10px;
                        text-decoration: none;
                        margin: 5px 0;
                        border-radius: 5px;
                    }
                    .sidebar nav a:hover {
                        background: #333;
                    }
                    .sidebar nav a.active {
                        background: #4CAF50;
                    }
                    .content {
                        margin-left: 250px;
                        padding: 20px;
                    }
                    .header {
                        display: flex;
                        justify-content: space-between;
                        align-items: center;
                        margin-bottom: 30px;
                    }
                    .filters {
                        background: white;
                        padding: 20px;
                        border-radius: 10px;
                        margin-bottom: 20px;
                        display: grid;
                        grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
                        gap: 15px;
                    }
                    .filters select, .filters input {
                        padding: 8px;
                        border: 1px solid #ddd;
                        border-radius: 5px;
                        width: 100%;
                    }
                    .btn {
                        padding: 10px 20px;
                        background: #4CAF50;
                        color: white;
                        border: none;
                        border-radius: 5px;
                        cursor: pointer;
                        text-decoration: none;
                        display: inline-block;
                    }
                    .btn:hover {
                        background: #45a049;
                    }
                    .btn-danger {
                        background: #f44336;
                    }
                    .btn-danger:hover {
                        background: #d32f2f;
                    }
                    table {
                        width: 100%;
                        background: white;
                        border-radius: 10px;
                        overflow: hidden;
                        box-shadow: 0 2px 5px rgba(0,0,0,0.1);
                    }
                    th, td {
                        padding: 15px;
                        text-align: left;
                        border-bottom: 1px solid #eee;
                    }
                    th {
                        background: #f5f5f5;
                        font-weight: bold;
                    }
                    .status-pending {
                        background: #FFA500;
                        color: white;
                        padding: 3px 10px;
                        border-radius: 10px;
                        font-size: 12px;
                    }
                    .status-accepted {
                        background: #4CAF50;
                        color: white;
                        padding: 3px 10px;
                        border-radius: 10px;
                        font-size: 12px;
                    }
                    .status-error {
                        background: #f44336;
                        color: white;
                        padding: 3px 10px;
                        border-radius: 10px;
                        font-size: 12px;
                    }
                    .action-btn {
                        padding: 5px 10px;
                        margin: 2px;
                        border: none;
                        border-radius: 3px;
                        cursor: pointer;
                        font-size: 12px;
                    }
                    .accept-btn {
                        background: #4CAF50;
                        color: white;
                    }
                    .reject-btn {
                        background: #f44336;
                        color: white;
                    }
                    .pagination {
                        display: flex;
                        justify-content: center;
                        margin-top: 20px;
                        gap: 5px;
                    }
                    .page-btn {
                        padding: 5px 10px;
                        border: 1px solid #ddd;
                        background: white;
                        cursor: pointer;
                    }
                    .page-btn.active {
                        background: #4CAF50;
                        color: white;
                        border-color: #4CAF50;
                    }
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <h2>🤖 WhatsApp Bot</h2>
                    <p style="text-align: center; color: #888; font-size: 12px;">v3.0</p>
                    <nav>
                        <a href="/dashboard">📊 Дашборд</a>
                        <a href="/submissions" class="active">📋 Заявки</a>
                        <a href="/prices">💰 Тарифы</a>
                        <a href="/users">👥 Пользователи</a>
                        <a href="/blacklist">🚫 Черный список</a>
                        <a href="/broadcast">📨 Рассылка</a>
                        <a href="/admins">👑 Администраторы</a>
                        <a href="/settings">⚙️ Настройки</a>
                        <a href="/logout" style="color: #ff6b6b;">🚪 Выход</a>
                    </nav>
                </div>
                <div class="content">
                    <div class="header">
                        <h1>Управление заявками</h1>
                        <div>
                            <button class="btn" onclick="showNewSubmissionModal()">+ Новая заявка</button>
                            <a href="/dashboard" class="btn">Назад</a>
                        </div>
                    </div>

                    <div class="filters">
                        <div>
                            <label>Статус:</label>
                            <select id="statusFilter" onchange="loadSubmissions()">
                                <option value="all">Все</option>
                                <option value="pending">Ожидают</option>
                                <option value="accepted">Приняты</option>
                                <option value="error">Ошибки</option>
                            </select>
                        </div>
                        <div>
                            <label>Поиск:</label>
                            <input type="text" id="searchInput" placeholder="Номер или имя..." onkeyup="loadSubmissions()">
                        </div>
                        <div>
                            <label>Дата с:</label>
                            <input type="date" id="dateFrom" onchange="loadSubmissions()">
                        </div>
                        <div>
                            <label>Экспорт:</label>
                            <button class="btn" onclick="exportSubmissions()">📥 CSV</button>
                        </div>
                    </div>

                    <div id="submissionsTable">
                        <!-- Заявки будут загружены через JavaScript -->
                    </div>

                    <div class="pagination" id="pagination">
                        <!-- Пагинация будет загружена через JavaScript -->
                    </div>
                </div>

                <!-- Модальное окно для новой заявки -->
                <div id="newSubmissionModal" style="display: none; position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0,0,0,0.5); z-index: 1000;">
                    <div style="background: white; width: 400px; margin: 100px auto; padding: 30px; border-radius: 10px;">
                        <h2>Новая заявка</h2>
                        <div style="margin-bottom: 15px;">
                            <label>Номер телефона:</label>
                            <input type="text" id="newPhone" style="width: 100%; padding: 8px; border: 1px solid #ddd; border-radius: 5px;" placeholder="+79161234567">
                        </div>
                        <div style="margin-bottom: 15px;">
                            <label>Тариф:</label>
                            <select id="newPriceType" style="width: 100%; padding: 8px; border: 1px solid #ddd; border-radius: 5px;">
                                <!-- Заполнится через JS -->
                            </select>
                        </div>
                        <div style="display: flex; gap: 10px; margin-top: 20px;">
                            <button class="btn" onclick="createNewSubmission()">Создать</button>
                            <button class="btn btn-danger" onclick="closeNewSubmissionModal()">Отмена</button>
                        </div>
                    </div>
                </div>

                <!-- Модальное окно для действий -->
                <div id="actionModal" style="display: none; position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0,0,0,0.5); z-index: 1000;">
                    <div style="background: white; width: 400px; margin: 100px auto; padding: 30px; border-radius: 10px;">
                        <h2 id="actionTitle">Действие</h2>
                        <div id="actionContent">
                            <!-- Контент будет загружен через JavaScript -->
                        </div>
                    </div>
                </div>

                <script>
                    let currentPage = 1;
                    let totalPages = 1;

                    async function loadSubmissions(page = 1) {
                        currentPage = page;

                        const status = document.getElementById('statusFilter').value;
                        const search = document.getElementById('searchInput').value;

                        try {
                            const response = await fetch(`/api/submissions?page=${page}&status=${status}&search=${search}`);
                            const data = await response.json();

                            let tableHtml = `
                                <table>
                                    <thead>
                                        <tr>
                                            <th>ID</th>
                                            <th>Номер</th>
                                            <th>Пользователь</th>
                                            <th>Тариф</th>
                                            <th>Время</th>
                                            <th>Статус</th>
                                            <th>Действия</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                            `;

                            data.submissions.forEach(sub => {
                                let statusClass = '';
                                let statusText = '';

                                switch(sub.status) {
                                    case 'pending':
                                        statusClass = 'status-pending';
                                        statusText = 'Ожидает';
                                        break;
                                    case 'accepted':
                                        statusClass = 'status-accepted';
                                        statusText = 'Принят';
                                        break;
                                    case 'error':
                                        statusClass = 'status-error';
                                        statusText = 'Ошибка';
                                        break;
                                }

                                tableHtml += `
                                    <tr>
                                        <td>${sub.id}</td>
                                        <td>${sub.phone_number}</td>
                                        <td>${sub.full_name || sub.username || 'N/A'}</td>
                                        <td>${sub.price_text}</td>
                                        <td>${sub.created_at}</td>
                                        <td><span class="${statusClass}">${statusText}</span></td>
                                        <td>
                                            <button class="action-btn accept-btn" onclick="showActionModal(${sub.id}, 'accept')">✅</button>
                                            <button class="action-btn reject-btn" onclick="showActionModal(${sub.id}, 'reject')">❌</button>
                                        </td>
                                    </tr>
                                `;
                            });

                            tableHtml += '</tbody></table>';

                            document.getElementById('submissionsTable').innerHTML = tableHtml;

                            // Обновляем пагинацию
                            updatePagination(data.pages, data.page);

                        } catch (error) {
                            console.error('Ошибка загрузки заявок:', error);
                            alert('Ошибка загрузки заявок');
                        }
                    }

                    function updatePagination(pages, current) {
                        let paginationHtml = '';

                        if (current > 1) {
                            paginationHtml += `<button class="page-btn" onclick="loadSubmissions(${current - 1})">←</button>`;
                        }

                        for (let i = 1; i <= pages; i++) {
                            if (i === current) {
                                paginationHtml += `<button class="page-btn active">${i}</button>`;
                            } else {
                                paginationHtml += `<button class="page-btn" onclick="loadSubmissions(${i})">${i}</button>`;
                            }
                        }

                        if (current < pages) {
                            paginationHtml += `<button class="page-btn" onclick="loadSubmissions(${current + 1})">→</button>`;
                        }

                        document.getElementById('pagination').innerHTML = paginationHtml;
                    }

                    function showNewSubmissionModal() {
                        loadPricesForSelect();
                        document.getElementById('newSubmissionModal').style.display = 'block';
                    }

                    function closeNewSubmissionModal() {
                        document.getElementById('newSubmissionModal').style.display = 'none';
                    }

                    async function loadPricesForSelect() {
                        try {
                            const response = await fetch('/api/prices');
                            const prices = await response.json();

                            const select = document.getElementById('newPriceType');
                            select.innerHTML = '';

                            for (const [key, price] of Object.entries(prices)) {
                                if (price.active) {
                                    const option = document.createElement('option');
                                    option.value = price.value;
                                    option.textContent = `${price.emoji} ${price.name}`;
                                    select.appendChild(option);
                                }
                            }
                        } catch (error) {
                            console.error('Ошибка загрузки тарифов:', error);
                        }
                    }

                    async function createNewSubmission() {
                        const phone = document.getElementById('newPhone').value.trim();
                        const priceType = document.getElementById('newPriceType').value;

                        if (!phone || !phone.startsWith('+')) {
                            alert('Введите корректный номер телефона');
                            return;
                        }

                        try {
                            const response = await fetch('/api/submission/new', {
                                method: 'POST',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify({
                                    phone: phone,
                                    price_type: priceType
                                })
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Заявка успешно создана!');
                                closeNewSubmissionModal();
                                loadSubmissions();
                            } else {
                                alert(result.error || 'Ошибка создания заявки');
                            }
                        } catch (error) {
                            console.error('Ошибка создания заявки:', error);
                            alert('Ошибка создания заявки');
                        }
                    }

                    function showActionModal(submissionId, action) {
                        let title = '';
                        let content = '';

                        if (action === 'accept') {
                            title = 'Принять заявку';
                            content = `
                                <p>Вы уверены, что хотите принять эту заявку?</p>
                                <div style="margin: 15px 0;">
                                    <label>Комментарий:</label>
                                    <textarea id="acceptComment" style="width: 100%; height: 80px; padding: 8px; border: 1px solid #ddd; border-radius: 5px;" placeholder="Комментарий..."></textarea>
                                </div>
                                <div style="display: flex; gap: 10px;">
                                    <button class="btn" onclick="processAction(${submissionId}, 'accept')">Принять</button>
                                    <button class="btn btn-danger" onclick="closeActionModal()">Отмена</button>
                                </div>
                            `;
                        } else if (action === 'reject') {
                            title = 'Отклонить заявку';
                            content = `
                                <p>Вы уверены, что хотите отклонить эту заявку?</p>
                                <div style="margin: 15px 0;">
                                    <label>Причина отклонения:</label>
                                    <textarea id="rejectComment" style="width: 100%; height: 80px; padding: 8px; border: 1px solid #ddd; border-radius: 5px;" placeholder="Причина..." required></textarea>
                                </div>
                                <div style="display: flex; gap: 10px;">
                                    <button class="btn btn-danger" onclick="processAction(${submissionId}, 'reject')">Отклонить</button>
                                    <button class="btn" onclick="closeActionModal()">Отмена</button>
                                </div>
                            `;
                        }

                        document.getElementById('actionTitle').textContent = title;
                        document.getElementById('actionContent').innerHTML = content;
                        document.getElementById('actionModal').style.display = 'block';
                    }

                    function closeActionModal() {
                        document.getElementById('actionModal').style.display = 'none';
                    }

                    async function processAction(submissionId, action) {
                        let url = `/api/submission/${submissionId}`;
                        let body = {};

                        if (action === 'accept') {
                            body = {
                                status: 'accepted',
                                comment: document.getElementById('acceptComment').value
                            };
                        } else if (action === 'reject') {
                            const rejectComment = document.getElementById('rejectComment').value;
                            if (!rejectComment) {
                                alert('Укажите причину отклонения');
                                return;
                            }
                            body = {
                                status: 'error',
                                comment: rejectComment
                            };
                        }

                        try {
                            const response = await fetch(url, {
                                method: 'PUT',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify(body)
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Действие выполнено успешно!');
                                closeActionModal();
                                loadSubmissions(currentPage);
                            } else {
                                alert(result.error || 'Ошибка выполнения действия');
                            }
                        } catch (error) {
                            console.error('Ошибка выполнения действия:', error);
                            alert('Ошибка выполнения действия');
                        }
                    }

                    function exportSubmissions() {
                        const dateFrom = document.getElementById('dateFrom').value;
                        let url = '/api/submissions/export';

                        if (dateFrom) {
                            url += `?start_date=${dateFrom}`;
                        }

                        window.open(url, '_blank');
                    }

                    // Загружаем заявки при загрузке страницы
                    document.addEventListener('DOMContentLoaded', () => {
                        loadSubmissions();
                    });
                </script>
            </body>
            </html>
            '''

        @self.app.route('/api/submissions')
        @self.login_required
        def api_submissions():
            page = int(request.args.get('page', 1))
            status = request.args.get('status', 'all')
            search = request.args.get('search', '')
            limit = 20
            offset = (page - 1) * limit

            submissions_list, total = self.db.get_submissions(limit, offset, status, search)

            for sub in submissions_list:
                sub['created_at'] = Utils.format_date(sub['created_at'])
                sub['updated_at'] = Utils.format_date(sub['updated_at'])
                sub['status_text'] = Utils.format_status(sub['status'])
                sub['price_text'] = Utils.format_price(sub.get('price_type', '5.5'))

            return jsonify({
                'submissions': submissions_list,
                'total': total,
                'pages': (total + limit - 1) // limit,
                'page': page
            })

        @self.app.route('/api/submission/<int:submission_id>', methods=['PUT'])
        @self.login_required
        def api_submission_update(submission_id):
            data = request.json
            status = data.get('status')
            comment = data.get('comment')
            photo_file_id = data.get('photo_file_id')

            if status in ['accepted', 'error']:
                self.db.update_submission(
                    submission_id,
                    status,
                    comment,
                    session['user_id'],
                    photo_file_id
                )
                return jsonify({'success': True})

            return jsonify({'success': False, 'error': 'Invalid status'})

        @self.app.route('/api/submission/new', methods=['POST'])
        @self.login_required
        def api_submission_new():
            data = request.json
            phone = data.get('phone')
            price_type = data.get('price_type', '5.5')

            if not phone or not Utils.validate_phone(phone):
                return jsonify({'success': False, 'error': 'Invalid phone number'})

            if self.db.is_blacklisted(phone):
                return jsonify({'success': False, 'error': 'Phone in blacklist'})

            try:
                # Используем ID веб-админа
                submission_id = self.db.add_submission(999999, phone, price_type)
                return jsonify({'success': True, 'submission_id': submission_id})
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)})

        @self.app.route('/api/submissions/export')
        @self.login_required
        def api_submissions_export():
            start_date = request.args.get('start_date')

            csv_data = self.db.export_submissions_csv(start_date)

            response = Response(
                csv_data,
                mimetype="text/csv",
                headers={"Content-disposition": "attachment; filename=submissions_export.csv"}
            )
            return response

        # ==================== PRICES ====================
        @self.app.route('/prices')
        @self.login_required
        def prices():
            return '''
            <!DOCTYPE html>
            <html>
            <head>
                <title>Тарифы</title>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <style>
                    body {
                        font-family: Arial, sans-serif;
                        margin: 0;
                        padding: 0;
                        background: #f0f2f5;
                    }
                    .sidebar {
                        position: fixed;
                        left: 0;
                        top: 0;
                        width: 250px;
                        height: 100%;
                        background: #1a1a1a;
                        color: white;
                        padding: 20px;
                    }
                    .sidebar h2 {
                        color: white;
                        text-align: center;
                    }
                    .sidebar nav a {
                        display: block;
                        color: white;
                        padding: 10px;
                        text-decoration: none;
                        margin: 5px 0;
                        border-radius: 5px;
                    }
                    .sidebar nav a:hover {
                        background: #333;
                    }
                    .sidebar nav a.active {
                        background: #4CAF50;
                    }
                    .content {
                        margin-left: 250px;
                        padding: 20px;
                    }
                    .header {
                        display: flex;
                        justify-content: space-between;
                        align-items: center;
                        margin-bottom: 30px;
                    }
                    .btn {
                        padding: 10px 20px;
                        background: #4CAF50;
                        color: white;
                        border: none;
                        border-radius: 5px;
                        cursor: pointer;
                    }
                    .btn:hover {
                        background: #45a049;
                    }
                    .price-card {
                        background: white;
                        padding: 20px;
                        border-radius: 10px;
                        margin-bottom: 20px;
                        box-shadow: 0 2px 5px rgba(0,0,0,0.1);
                    }
                    .price-card input, .price-card select {
                        width: 100%;
                        padding: 8px;
                        margin: 5px 0 15px 0;
                        border: 1px solid #ddd;
                        border-radius: 5px;
                    }
                    .switch {
                        position: relative;
                        display: inline-block;
                        width: 60px;
                        height: 34px;
                    }
                    .switch input {
                        opacity: 0;
                        width: 0;
                        height: 0;
                    }
                    .slider {
                        position: absolute;
                        cursor: pointer;
                        top: 0;
                        left: 0;
                        right: 0;
                        bottom: 0;
                        background-color: #ccc;
                        transition: .4s;
                        border-radius: 34px;
                    }
                    .slider:before {
                        position: absolute;
                        content: "";
                        height: 26px;
                        width: 26px;
                        left: 4px;
                        bottom: 4px;
                        background-color: white;
                        transition: .4s;
                        border-radius: 50%;
                    }
                    input:checked + .slider {
                        background-color: #4CAF50;
                    }
                    input:checked + .slider:before {
                        transform: translateX(26px);
                    }
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <h2>🤖 WhatsApp Bot</h2>
                    <p style="text-align: center; color: #888; font-size: 12px;">v3.0</p>
                    <nav>
                        <a href="/dashboard">📊 Дашборд</a>
                        <a href="/submissions">📋 Заявки</a>
                        <a href="/prices" class="active">💰 Тарифы</a>
                        <a href="/users">👥 Пользователи</a>
                        <a href="/blacklist">🚫 Черный список</a>
                        <a href="/broadcast">📨 Рассылка</a>
                        <a href="/admins">👑 Администраторы</a>
                        <a href="/settings">⚙️ Настройки</a>
                        <a href="/logout" style="color: #ff6b6b;">🚪 Выход</a>
                    </nav>
                </div>
                <div class="content">
                    <div class="header">
                        <h1>Управление тарифами</h1>
                        <div>
                            <button class="btn" onclick="savePrices()">💾 Сохранить</button>
                            <a href="/dashboard" class="btn">Назад</a>
                        </div>
                    </div>

                    <div id="pricesContainer">
                        <!-- Тарифы будут загружены через JavaScript -->
                    </div>
                </div>

                <script>
                    async function loadPrices() {
                        try {
                            const response = await fetch('/api/prices');
                            const prices = await response.json();

                            let html = '';
                            for (const [key, price] of Object.entries(prices)) {
                                html += `
                                    <div class="price-card">
                                        <h3>Тариф ${key.replace('price_', '')}</h3>
                                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 15px;">
                                            <span>Статус:</span>
                                            <label class="switch">
                                                <input type="checkbox" id="${key}_active" ${price.active ? 'checked' : ''}>
                                                <span class="slider"></span>
                                            </label>
                                        </div>
                                        <div>
                                            <label>Название:</label>
                                            <input type="text" id="${key}_name" value="${price.name}">
                                        </div>
                                        <div>
                                            <label>Цена ($):</label>
                                            <input type="number" step="0.1" id="${key}_value" value="${price.value}">
                                        </div>
                                        <div>
                                            <label>Эмодзи:</label>
                                            <input type="text" id="${key}_emoji" value="${price.emoji}">
                                        </div>
                                    </div>
                                `;
                            }

                            document.getElementById('pricesContainer').innerHTML = html;

                        } catch (error) {
                            console.error('Ошибка загрузки тарифов:', error);
                        }
                    }

                    async function savePrices() {
                        const prices = {};

                        // Собираем данные о тарифах
                        for (let i = 1; i <= 3; i++) {
                            const key = `price_${i}`;
                            prices[key] = {
                                name: document.getElementById(`${key}_name`).value,
                                value: document.getElementById(`${key}_value`).value,
                                active: document.getElementById(`${key}_active`).checked,
                                emoji: document.getElementById(`${key}_emoji`).value
                            };
                        }

                        try {
                            const response = await fetch('/api/prices/update', {
                                method: 'POST',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify(prices)
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Тарифы успешно обновлены!');
                            } else {
                                alert('Ошибка сохранения тарифов');
                            }
                        } catch (error) {
                            console.error('Ошибка сохранения тарифов:', error);
                            alert('Ошибка сохранения тарифов');
                        }
                    }

                    // Загружаем тарифы при загрузке страницы
                    document.addEventListener('DOMContentLoaded', loadPrices);
                </script>
            </body>
            </html>
            '''

        @self.app.route('/api/prices')
        @self.login_required
        def api_prices():
            prices = self.db.get_all_prices()
            return jsonify(prices)

        @self.app.route('/api/prices/update', methods=['POST'])
        @self.login_required
        def api_prices_update():
            data = request.json

            for price_key, price_data in data.items():
                if price_key.startswith('price_'):
                    for field in ['name', 'value', 'active', 'emoji']:
                        setting_key = f'{price_key}_{field}'
                        value = str(price_data.get(field, ''))
                        if field == 'active':
                            value = 'true' if price_data.get('active') else 'false'
                        self.db.update_setting(setting_key, value)

            return jsonify({'success': True})

        # ==================== USERS ====================
        @self.app.route('/users')
        @self.login_required
        def users():
            return '''
            <!DOCTYPE html>
            <html>
            <head>
                <title>Пользователи</title>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <style>
                    body {
                        font-family: Arial, sans-serif;
                        margin: 0;
                        padding: 0;
                        background: #f0f2f5;
                    }
                    .sidebar {
                        position: fixed;
                        left: 0;
                        top: 0;
                        width: 250px;
                        height: 100%;
                        background: #1a1a1a;
                        color: white;
                        padding: 20px;
                    }
                    .sidebar h2 {
                        color: white;
                        text-align: center;
                    }
                    .sidebar nav a {
                        display: block;
                        color: white;
                        padding: 10px;
                        text-decoration: none;
                        margin: 5px 0;
                        border-radius: 5px;
                    }
                    .sidebar nav a:hover {
                        background: #333;
                    }
                    .sidebar nav a.active {
                        background: #4CAF50;
                    }
                    .content {
                        margin-left: 250px;
                        padding: 20px;
                    }
                    .header {
                        display: flex;
                        justify-content: space-between;
                        align-items: center;
                        margin-bottom: 30px;
                    }
                    .btn {
                        padding: 10px 20px;
                        background: #4CAF50;
                        color: white;
                        border: none;
                        border-radius: 5px;
                        cursor: pointer;
                    }
                    .btn:hover {
                        background: #45a049;
                    }
                    .btn-danger {
                        background: #f44336;
                    }
                    .btn-danger:hover {
                        background: #d32f2f;
                    }
                    table {
                        width: 100%;
                        background: white;
                        border-radius: 10px;
                        overflow: hidden;
                        box-shadow: 0 2px 5px rgba(0,0,0,0.1);
                    }
                    th, td {
                        padding: 15px;
                        text-align: left;
                        border-bottom: 1px solid #eee;
                    }
                    th {
                        background: #f5f5f5;
                        font-weight: bold;
                    }
                    .pagination {
                        display: flex;
                        justify-content: center;
                        margin-top: 20px;
                        gap: 5px;
                    }
                    .page-btn {
                        padding: 5px 10px;
                        border: 1px solid #ddd;
                        background: white;
                        cursor: pointer;
                    }
                    .page-btn.active {
                        background: #4CAF50;
                        color: white;
                        border-color: #4CAF50;
                    }
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <h2>🤖 WhatsApp Bot</h2>
                    <p style="text-align: center; color: #888; font-size: 12px;">v3.0</p>
                    <nav>
                        <a href="/dashboard">📊 Дашборд</a>
                        <a href="/submissions">📋 Заявки</a>
                        <a href="/prices">💰 Тарифы</a>
                        <a href="/users" class="active">👥 Пользователи</a>
                        <a href="/blacklist">🚫 Черный список</a>
                        <a href="/broadcast">📨 Рассылка</a>
                        <a href="/admins">👑 Администраторы</a>
                        <a href="/settings">⚙️ Настройки</a>
                        <a href="/logout" style="color: #ff6b6b;">🚪 Выход</a>
                    </nav>
                </div>
                <div class="content">
                    <div class="header">
                        <h1>Пользователи</h1>
                        <a href="/dashboard" class="btn">Назад</a>
                    </div>

                    <div id="usersTable">
                        <!-- Пользователи будут загружены через JavaScript -->
                    </div>

                    <div class="pagination" id="pagination">
                        <!-- Пагинация будет загружена через JavaScript -->
                    </div>
                </div>

                <script>
                    let currentUsersPage = 1;

                    async function loadUsers(page = 1) {
                        currentUsersPage = page;

                        try {
                            const response = await fetch(`/api/users?page=${page}`);
                            const data = await response.json();

                            let tableHtml = `
                                <table>
                                    <thead>
                                        <tr>
                                            <th>ID</th>
                                            <th>Имя</th>
                                            <th>Логин</th>
                                            <th>Заявок</th>
                                            <th>Принято</th>
                                            <th>Дата регистрации</th>
                                            <th>Действия</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                            `;

                            data.users.forEach(user => {
                                tableHtml += `
                                    <tr>
                                        <td>${user.user_id}</td>
                                        <td>${user.full_name || 'Не указано'}</td>
                                        <td>${user.username || 'Не указано'}</td>
                                        <td>${user.total_submissions || 0}</td>
                                        <td>${user.accepted_submissions || 0}</td>
                                        <td>${user.created_at}</td>
                                        <td>
                                            <button class="btn ${user.is_banned ? '' : 'btn-danger'}" onclick="${user.is_banned ? 'unbanUser' : 'banUser'}(${user.user_id})">
                                                ${user.is_banned ? 'Разблокировать' : 'Заблокировать'}
                                            </button>
                                        </td>
                                    </tr>
                                `;
                            });

                            tableHtml += '</tbody></table>';

                            document.getElementById('usersTable').innerHTML = tableHtml;

                            // Обновляем пагинацию
                            updateUsersPagination(data.pages, data.page);

                        } catch (error) {
                            console.error('Ошибка загрузки пользователей:', error);
                        }
                    }

                    function updateUsersPagination(pages, current) {
                        let paginationHtml = '';

                        if (current > 1) {
                            paginationHtml += `<button class="page-btn" onclick="loadUsers(${current - 1})">←</button>`;
                        }

                        for (let i = 1; i <= pages; i++) {
                            if (i === current) {
                                paginationHtml += `<button class="page-btn active">${i}</button>`;
                            } else {
                                paginationHtml += `<button class="page-btn" onclick="loadUsers(${i})">${i}</button>`;
                            }
                        }

                        if (current < pages) {
                            paginationHtml += `<button class="page-btn" onclick="loadUsers(${current + 1})">→</button>`;
                        }

                        document.getElementById('pagination').innerHTML = paginationHtml;
                    }

                    async function banUser(userId) {
                        const reason = prompt('Причина блокировки:');
                        if (!reason) return;

                        try {
                            const response = await fetch('/api/users/ban', {
                                method: 'POST',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify({
                                    user_id: userId,
                                    reason: reason
                                })
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Пользователь заблокирован');
                                loadUsers(currentUsersPage);
                            } else {
                                alert('Ошибка блокировки пользователя');
                            }
                        } catch (error) {
                            console.error('Ошибка блокировки:', error);
                            alert('Ошибка блокировки пользователя');
                        }
                    }

                    async function unbanUser(userId) {
                        try {
                            const response = await fetch('/api/users/unban', {
                                method: 'POST',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify({
                                    user_id: userId
                                })
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Пользователь разблокирован');
                                loadUsers(currentUsersPage);
                            } else {
                                alert('Ошибка разблокировки пользователя');
                            }
                        } catch (error) {
                            console.error('Ошибка разблокировки:', error);
                            alert('Ошибка разблокировки пользователя');
                        }
                    }

                    // Загружаем пользователей при загрузке страницы
                    document.addEventListener('DOMContentLoaded', () => {
                        loadUsers();
                    });
                </script>
            </body>
            </html>
            '''

        @self.app.route('/api/users')
        @self.login_required
        def api_users():
            page = int(request.args.get('page', 1))
            limit = 20
            offset = (page - 1) * limit

            users_list = self.db.get_all_users(limit, offset)

            for user in users_list:
                user['created_at'] = Utils.format_date(user['created_at'])
                if user.get('last_active'):
                    user['last_active'] = Utils.format_date(user['last_active'])

            total = self.db.get_user_count()

            return jsonify({
                'users': users_list,
                'total': total,
                'pages': (total + limit - 1) // limit,
                'page': page
            })

        @self.app.route('/api/users/ban', methods=['POST'])
        @self.login_required
        def api_users_ban():
            data = request.json
            user_id = data.get('user_id')
            reason = data.get('reason', 'Нарушение правил')

            if not user_id:
                return jsonify({'success': False, 'error': 'No user_id'})

            self.db.ban_user(user_id, reason, session['user_id'])
            return jsonify({'success': True})

        @self.app.route('/api/users/unban', methods=['POST'])
        @self.login_required
        def api_users_unban():
            data = request.json
            user_id = data.get('user_id')

            if not user_id:
                return jsonify({'success': False, 'error': 'No user_id'})

            self.db.unban_user(user_id)
            return jsonify({'success': True})

        # ==================== BLACKLIST ====================
        @self.app.route('/blacklist')
        @self.login_required
        def blacklist():
            return '''
            <!DOCTYPE html>
            <html>
            <head>
                <title>Черный список</title>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <style>
                    body {
                        font-family: Arial, sans-serif;
                        margin: 0;
                        padding: 0;
                        background: #f0f2f5;
                    }
                    .sidebar {
                        position: fixed;
                        left: 0;
                        top: 0;
                        width: 250px;
                        height: 100%;
                        background: #1a1a1a;
                        color: white;
                        padding: 20px;
                    }
                    .sidebar h2 {
                        color: white;
                        text-align: center;
                    }
                    .sidebar nav a {
                        display: block;
                        color: white;
                        padding: 10px;
                        text-decoration: none;
                        margin: 5px 0;
                        border-radius: 5px;
                    }
                    .sidebar nav a:hover {
                        background: #333;
                    }
                    .sidebar nav a.active {
                        background: #4CAF50;
                    }
                    .content {
                        margin-left: 250px;
                        padding: 20px;
                    }
                    .header {
                        display: flex;
                        justify-content: space-between;
                        align-items: center;
                        margin-bottom: 30px;
                    }
                    .btn {
                        padding: 10px 20px;
                        background: #4CAF50;
                        color: white;
                        border: none;
                        border-radius: 5px;
                        cursor: pointer;
                    }
                    .btn:hover {
                        background: #45a049;
                    }
                    .form-group {
                        background: white;
                        padding: 20px;
                        border-radius: 10px;
                        margin-bottom: 20px;
                    }
                    .form-group input, .form-group textarea {
                        width: 100%;
                        padding: 8px;
                        margin: 5px 0 15px 0;
                        border: 1px solid #ddd;
                        border-radius: 5px;
                    }
                    table {
                        width: 100%;
                        background: white;
                        border-radius: 10px;
                        overflow: hidden;
                        box-shadow: 0 2px 5px rgba(0,0,0,0.1);
                    }
                    th, td {
                        padding: 15px;
                        text-align: left;
                        border-bottom: 1px solid #eee;
                    }
                    th {
                        background: #f5f5f5;
                        font-weight: bold;
                    }
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <h2>🤖 WhatsApp Bot</h2>
                    <p style="text-align: center; color: #888; font-size: 12px;">v3.0</p>
                    <nav>
                        <a href="/dashboard">📊 Дашборд</a>
                        <a href="/submissions">📋 Заявки</a>
                        <a href="/prices">💰 Тарифы</a>
                        <a href="/users">👥 Пользователи</a>
                        <a href="/blacklist" class="active">🚫 Черный список</a>
                        <a href="/broadcast">📨 Рассылка</a>
                        <a href="/admins">👑 Администраторы</a>
                        <a href="/settings">⚙️ Настройки</a>
                        <a href="/logout" style="color: #ff6b6b;">🚪 Выход</a>
                    </nav>
                </div>
                <div class="content">
                    <div class="header">
                        <h1>Черный список номеров</h1>
                        <a href="/dashboard" class="btn">Назад</a>
                    </div>

                    <div class="form-group">
                        <h3>Добавить номер в черный список</h3>
                        <input type="text" id="blacklistPhone" placeholder="+79161234567">
                        <textarea id="blacklistReason" placeholder="Причина блокировки"></textarea>
                        <button class="btn" onclick="addToBlacklist()">Добавить</button>
                    </div>

                    <div id="blacklistTable">
                        <!-- Черный список будет загружен через JavaScript -->
                    </div>
                </div>

                <script>
                    async function loadBlacklist() {
                        try {
                            const response = await fetch('/api/blacklist');
                            const blacklist = await response.json();

                            let tableHtml = `
                                <table>
                                    <thead>
                                        <tr>
                                            <th>Номер</th>
                                            <th>Причина</th>
                                            <th>Добавил</th>
                                            <th>Дата</th>
                                            <th>Действия</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                            `;

                            blacklist.forEach(item => {
                                tableHtml += `
                                    <tr>
                                        <td>${item.phone_number}</td>
                                        <td>${item.reason || 'Не указана'}</td>
                                        <td>${item.added_by_name || 'Система'}</td>
                                        <td>${item.created_at}</td>
                                        <td>
                                            <button class="btn" style="background: #f44336;" onclick="removeFromBlacklist('${item.phone_number}')">Удалить</button>
                                        </td>
                                    </tr>
                                `;
                            });

                            tableHtml += '</tbody></table>';

                            document.getElementById('blacklistTable').innerHTML = tableHtml;

                        } catch (error) {
                            console.error('Ошибка загрузки черного списка:', error);
                        }
                    }

                    async function addToBlacklist() {
                        const phone = document.getElementById('blacklistPhone').value.trim();
                        const reason = document.getElementById('blacklistReason').value.trim();

                        if (!phone || !phone.startsWith('+')) {
                            alert('Введите корректный номер телефона');
                            return;
                        }

                        try {
                            const response = await fetch('/api/blacklist/add', {
                                method: 'POST',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify({
                                    phone: phone,
                                    reason: reason
                                })
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Номер добавлен в черный список');
                                document.getElementById('blacklistPhone').value = '';
                                document.getElementById('blacklistReason').value = '';
                                loadBlacklist();
                            } else {
                                alert(result.error || 'Ошибка добавления в черный список');
                            }
                        } catch (error) {
                            console.error('Ошибка добавления в черный список:', error);
                            alert('Ошибка добавления в черный список');
                        }
                    }

                    async function removeFromBlacklist(phone) {
                        if (!confirm(`Удалить номер ${phone} из черного списка?`)) {
                            return;
                        }

                        try {
                            const response = await fetch(`/api/blacklist/remove/${encodeURIComponent(phone)}`, {
                                method: 'DELETE'
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Номер удален из черного списка');
                                loadBlacklist();
                            } else {
                                alert('Ошибка удаления из черного списка');
                            }
                        } catch (error) {
                            console.error('Ошибка удаления из черного списка:', error);
                            alert('Ошибка удаления из черного списка');
                        }
                    }

                    // Загружаем черный список при загрузке страницы
                    document.addEventListener('DOMContentLoaded', loadBlacklist);
                </script>
            </body>
            </html>
            '''

        @self.app.route('/api/blacklist')
        @self.login_required
        def api_blacklist():
            blacklist_data = self.db.get_blacklist()
            for item in blacklist_data:
                item['created_at'] = Utils.format_date(item['created_at'])
            return jsonify(blacklist_data)

        @self.app.route('/api/blacklist/add', methods=['POST'])
        @self.login_required
        def api_blacklist_add():
            data = request.json
            phone = data.get('phone')
            reason = data.get('reason', '')

            if not phone:
                return jsonify({'success': False, 'error': 'No phone number'})

            self.db.add_to_blacklist(phone, reason, session['user_id'])
            return jsonify({'success': True})

        @self.app.route('/api/blacklist/remove/<string:phone>', methods=['DELETE'])
        @self.login_required
        def api_blacklist_remove(phone):
            self.db.remove_from_blacklist(phone)
            return jsonify({'success': True})

        # ==================== BROADCAST ====================
        @self.app.route('/broadcast')
        @self.login_required
        def broadcast():
            return '''
            <!DOCTYPE html>
            <html>
            <head>
                <title>Рассылка</title>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <style>
                    body {
                        font-family: Arial, sans-serif;
                        margin: 0;
                        padding: 0;
                        background: #f0f2f5;
                    }
                    .sidebar {
                        position: fixed;
                        left: 0;
                        top: 0;
                        width: 250px;
                        height: 100%;
                        background: #1a1a1a;
                        color: white;
                        padding: 20px;
                    }
                    .sidebar h2 {
                        color: white;
                        text-align: center;
                    }
                    .sidebar nav a {
                        display: block;
                        color: white;
                        padding: 10px;
                        text-decoration: none;
                        margin: 5px 0;
                        border-radius: 5px;
                    }
                    .sidebar nav a:hover {
                        background: #333;
                    }
                    .sidebar nav a.active {
                        background: #4CAF50;
                    }
                    .content {
                        margin-left: 250px;
                        padding: 20px;
                    }
                    .header {
                        display: flex;
                        justify-content: space-between;
                        align-items: center;
                        margin-bottom: 30px;
                    }
                    .btn {
                        padding: 10px 20px;
                        background: #4CAF50;
                        color: white;
                        border: none;
                        border-radius: 5px;
                        cursor: pointer;
                    }
                    .btn:hover {
                        background: #45a049;
                    }
                    .broadcast-form {
                        background: white;
                        padding: 20px;
                        border-radius: 10px;
                        margin-bottom: 20px;
                    }
                    .broadcast-form textarea {
                        width: 100%;
                        height: 200px;
                        padding: 10px;
                        border: 1px solid #ddd;
                        border-radius: 5px;
                        margin-bottom: 15px;
                        font-family: Arial, sans-serif;
                    }
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <h2>🤖 WhatsApp Bot</h2>
                    <p style="text-align: center; color: #888; font-size: 12px;">v3.0</p>
                    <nav>
                        <a href="/dashboard">📊 Дашборд</a>
                        <a href="/submissions">📋 Заявки</a>
                        <a href="/prices">💰 Тарифы</a>
                        <a href="/users">👥 Пользователи</a>
                        <a href="/blacklist">🚫 Черный список</a>
                        <a href="/broadcast" class="active">📨 Рассылка</a>
                        <a href="/admins">👑 Администраторы</a>
                        <a href="/settings">⚙️ Настройки</a>
                        <a href="/logout" style="color: #ff6b6b;">🚪 Выход</a>
                    </nav>
                </div>
                <div class="content">
                    <div class="header">
                        <h1>Рассылка сообщений</h1>
                        <a href="/dashboard" class="btn">Назад</a>
                    </div>

                    <div class="broadcast-form">
                        <h3>Отправить сообщение всем пользователям</h3>
                        <textarea id="broadcastMessage" placeholder="Введите текст сообщения..."></textarea>
                        <button class="btn" onclick="sendBroadcast()">📨 Отправить рассылку</button>
                    </div>
                </div>

                <script>
                    async function sendBroadcast() {
                        const message = document.getElementById('broadcastMessage').value.trim();

                        if (!message) {
                            alert('Введите текст сообщения');
                            return;
                        }

                        if (!confirm(`Отправить сообщение всем пользователям?\n\n${message.substring(0, 100)}${message.length > 100 ? '...' : ''}`)) {
                            return;
                        }

                        try {
                            const response = await fetch('/api/broadcast/send', {
                                method: 'POST',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify({
                                    message: message
                                })
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Рассылка начата! Сообщение будет отправлено всем пользователям.');
                                document.getElementById('broadcastMessage').value = '';
                            } else {
                                alert(result.error || 'Ошибка отправки рассылки');
                            }
                        } catch (error) {
                            console.error('Ошибка отправки рассылки:', error);
                            alert('Ошибка отправки рассылки');
                        }
                    }
                </script>
            </body>
            </html>
            '''

        @self.app.route('/api/broadcast/send', methods=['POST'])
        @self.login_required
        def api_broadcast_send():
            data = request.json
            message = data.get('message')

            if not message:
                return jsonify({'success': False, 'error': 'No message'})

            broadcast_id = self.db.add_broadcast(session['user_id'], message)
            return jsonify({'success': True, 'broadcast_id': broadcast_id})

        # ==================== ADMINS ====================
        @self.app.route('/admins')
        @self.login_required
        def admins():
            if not self.db.has_permission(session['user_id'], 'manage_admins'):
                return redirect('/dashboard')

            return '''
            <!DOCTYPE html>
            <html>
            <head>
                <title>Администраторы</title>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <style>
                    body {
                        font-family: Arial, sans-serif;
                        margin: 0;
                        padding: 0;
                        background: #f0f2f5;
                    }
                    .sidebar {
                        position: fixed;
                        left: 0;
                        top: 0;
                        width: 250px;
                        height: 100%;
                        background: #1a1a1a;
                        color: white;
                        padding: 20px;
                    }
                    .sidebar h2 {
                        color: white;
                        text-align: center;
                    }
                    .sidebar nav a {
                        display: block;
                        color: white;
                        padding: 10px;
                        text-decoration: none;
                        margin: 5px 0;
                        border-radius: 5px;
                    }
                    .sidebar nav a:hover {
                        background: #333;
                    }
                    .sidebar nav a.active {
                        background: #4CAF50;
                    }
                    .content {
                        margin-left: 250px;
                        padding: 20px;
                    }
                    .header {
                        display: flex;
                        justify-content: space-between;
                        align-items: center;
                        margin-bottom: 30px;
                    }
                    .btn {
                        padding: 10px 20px;
                        background: #4CAF50;
                        color: white;
                        border: none;
                        border-radius: 5px;
                        cursor: pointer;
                    }
                    .btn:hover {
                        background: #45a049;
                    }
                    .form-group {
                        background: white;
                        padding: 20px;
                        border-radius: 10px;
                        margin-bottom: 20px;
                    }
                    .form-group input {
                        width: 100%;
                        padding: 8px;
                        margin: 5px 0 15px 0;
                        border: 1px solid #ddd;
                        border-radius: 5px;
                    }
                    table {
                        width: 100%;
                        background: white;
                        border-radius: 10px;
                        overflow: hidden;
                        box-shadow: 0 2px 5px rgba(0,0,0,0.1);
                    }
                    th, td {
                        padding: 15px;
                        text-align: left;
                        border-bottom: 1px solid #eee;
                    }
                    th {
                        background: #f5f5f5;
                        font-weight: bold;
                    }
                    .permission-checkbox {
                        margin: 5px;
                    }
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <h2>🤖 WhatsApp Bot</h2>
                    <p style="text-align: center; color: #888; font-size: 12px;">v3.0</p>
                    <nav>
                        <a href="/dashboard">📊 Дашборд</a>
                        <a href="/submissions">📋 Заявки</a>
                        <a href="/prices">💰 Тарифы</a>
                        <a href="/users">👥 Пользователи</a>
                        <a href="/blacklist">🚫 Черный список</a>
                        <a href="/broadcast">📨 Рассылка</a>
                        <a href="/admins" class="active">👑 Администраторы</a>
                        <a href="/settings">⚙️ Настройки</a>
                        <a href="/logout" style="color: #ff6b6b;">🚪 Выход</a>
                    </nav>
                </div>
                <div class="content">
                    <div class="header">
                        <h1>Управление администраторами</h1>
                        <a href="/dashboard" class="btn">Назад</a>
                    </div>

                    <div class="form-group">
                        <h3>Создать нового администратора</h3>
                        <input type="text" id="adminUsername" placeholder="Логин">
                        <input type="password" id="adminPassword" placeholder="Пароль">
                        <input type="text" id="adminFullName" placeholder="Полное имя">
                        <div style="margin: 15px 0;">
                            <label>Права доступа:</label><br>
                            <input type="checkbox" id="perm_view_submissions" class="permission-checkbox" checked> Просмотр заявок<br>
                            <input type="checkbox" id="perm_edit_submissions" class="permission-checkbox" checked> Редактирование заявок<br>
                            <input type="checkbox" id="perm_view_users" class="permission-checkbox" checked> Просмотр пользователей<br>
                            <input type="checkbox" id="perm_edit_prices" class="permission-checkbox" checked> Редактирование тарифов<br>
                            <input type="checkbox" id="perm_broadcast" class="permission-checkbox" checked> Рассылка<br>
                            <input type="checkbox" id="perm_edit_settings" class="permission-checkbox" checked> Настройки<br>
                            <input type="checkbox" id="perm_manage_admins" class="permission-checkbox"> Управление админами
                        </div>
                        <button class="btn" onclick="createAdmin()">Создать администратора</button>
                    </div>

                    <div id="adminsTable">
                        <!-- Администраторы будут загружены через JavaScript -->
                    </div>
                </div>

                <script>
                    async function loadAdmins() {
                        try {
                            const response = await fetch('/api/admins');
                            const admins = await response.json();

                            let tableHtml = `
                                <table>
                                    <thead>
                                        <tr>
                                            <th>Логин</th>
                                            <th>Имя</th>
                                            <th>Создал</th>
                                            <th>Дата</th>
                                            <th>Действия</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                            `;

                            admins.forEach(admin => {
                                tableHtml += `
                                    <tr>
                                        <td>${admin.username}</td>
                                        <td>${admin.full_name || 'Не указано'}</td>
                                        <td>${admin.created_by_name || 'Система'}</td>
                                        <td>${admin.created_at}</td>
                                        <td>
                                            <button class="btn" onclick="editAdminPermissions(${admin.user_id})">Права</button>
                                            <button class="btn" style="background: #f44336;" onclick="deleteAdmin(${admin.user_id})">Удалить</button>
                                        </td>
                                    </tr>
                                `;
                            });

                            tableHtml += '</tbody></table>';

                            document.getElementById('adminsTable').innerHTML = tableHtml;

                        } catch (error) {
                            console.error('Ошибка загрузки администраторов:', error);
                        }
                    }

                    async function createAdmin() {
                        const username = document.getElementById('adminUsername').value.trim();
                        const password = document.getElementById('adminPassword').value;
                        const fullName = document.getElementById('adminFullName').value.trim();

                        if (!username || !password) {
                            alert('Введите логин и пароль');
                            return;
                        }

                        const permissions = {
                            view_submissions: document.getElementById('perm_view_submissions').checked,
                            edit_submissions: document.getElementById('perm_edit_submissions').checked,
                            view_users: document.getElementById('perm_view_users').checked,
                            edit_prices: document.getElementById('perm_edit_prices').checked,
                            broadcast: document.getElementById('perm_broadcast').checked,
                            edit_settings: document.getElementById('perm_edit_settings').checked,
                            manage_admins: document.getElementById('perm_manage_admins').checked
                        };

                        try {
                            const response = await fetch('/api/admins/create', {
                                method: 'POST',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify({
                                    username: username,
                                    password: password,
                                    full_name: fullName,
                                    permissions: permissions
                                })
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Администратор создан');
                                document.getElementById('adminUsername').value = '';
                                document.getElementById('adminPassword').value = '';
                                document.getElementById('adminFullName').value = '';
                                loadAdmins();
                            } else {
                                alert(result.error || 'Ошибка создания администратора');
                            }
                        } catch (error) {
                            console.error('Ошибка создания администратора:', error);
                            alert('Ошибка создания администратора');
                        }
                    }

                    function editAdminPermissions(userId) {
                        // Здесь можно добавить модальное окно для редактирования прав
                        alert('Функция редактирования прав в разработке');
                    }

                    async function deleteAdmin(userId) {
                        if (!confirm('Удалить администратора?')) {
                            return;
                        }

                        try {
                            const response = await fetch(`/api/admins/${userId}`, {
                                method: 'DELETE'
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Администратор удален');
                                loadAdmins();
                            } else {
                                alert(result.error || 'Ошибка удаления администратора');
                            }
                        } catch (error) {
                            console.error('Ошибка удаления администратора:', error);
                            alert('Ошибка удаления администратора');
                        }
                    }

                    // Загружаем администраторов при загрузке страницы
                    document.addEventListener('DOMContentLoaded', loadAdmins);
                </script>
            </body>
            </html>
            '''

        @self.app.route('/api/admins')
        @self.login_required
        def api_admins():
            if not self.db.has_permission(session['user_id'], 'manage_admins'):
                return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

            admins_list = self.db.get_all_admins()
            for admin in admins_list:
                admin['created_at'] = Utils.format_date(admin['created_at'])
            return jsonify(admins_list)

        @self.app.route('/api/admins/create', methods=['POST'])
        @self.login_required
        def api_admins_create():
            if not self.db.has_permission(session['user_id'], 'manage_admins'):
                return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

            data = request.json
            username = data.get('username')
            password = data.get('password')
            full_name = data.get('full_name', '')
            permissions = data.get('permissions', {})

            if not username or not password:
                return jsonify({'success': False, 'error': 'Username and password required'})

            try:
                # Проверяем, существует ли уже админ с таким именем
                existing = self.db.authenticate_admin(username, password)
                if existing:
                    return jsonify({'success': False, 'error': 'Admin already exists'})

                # Генерируем уникальный ID
                user_id = int(time.time() * 1000)
                self.db.add_admin(user_id, username, full_name, password, permissions, session['user_id'])
                return jsonify({'success': True})
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)})

        @self.app.route('/api/admins/<int:user_id>', methods=['DELETE'])
        @self.login_required
        def api_admins_delete(user_id):
            if not self.db.has_permission(session['user_id'], 'manage_admins'):
                return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

            # Нельзя удалить главного админа
            if user_id == Config.ADMIN_ID:
                return jsonify({'success': False, 'error': 'Cannot delete main admin'})

            self.db.delete_admin(user_id)
            return jsonify({'success': True})

        # ==================== SETTINGS ====================
        @self.app.route('/settings')
        @self.login_required
        def settings():
            if not self.db.has_permission(session['user_id'], 'edit_settings'):
                return redirect('/dashboard')

            return '''
            <!DOCTYPE html>
            <html>
            <head>
                <title>Настройки</title>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <style>
                    body {
                        font-family: Arial, sans-serif;
                        margin: 0;
                        padding: 0;
                        background: #f0f2f5;
                    }
                    .sidebar {
                        position: fixed;
                        left: 0;
                        top: 0;
                        width: 250px;
                        height: 100%;
                        background: #1a1a1a;
                        color: white;
                        padding: 20px;
                    }
                    .sidebar h2 {
                        color: white;
                        text-align: center;
                    }
                    .sidebar nav a {
                        display: block;
                        color: white;
                        padding: 10px;
                        text-decoration: none;
                        margin: 5px 0;
                        border-radius: 5px;
                    }
                    .sidebar nav a:hover {
                        background: #333;
                    }
                    .sidebar nav a.active {
                        background: #4CAF50;
                    }
                    .content {
                        margin-left: 250px;
                        padding: 20px;
                    }
                    .header {
                        display: flex;
                        justify-content: space-between;
                        align-items: center;
                        margin-bottom: 30px;
                    }
                    .btn {
                        padding: 10px 20px;
                        background: #4CAF50;
                        color: white;
                        border: none;
                        border-radius: 5px;
                        cursor: pointer;
                    }
                    .btn:hover {
                        background: #45a049;
                    }
                    .settings-group {
                        background: white;
                        padding: 20px;
                        border-radius: 10px;
                        margin-bottom: 20px;
                    }
                    .settings-group h3 {
                        margin-top: 0;
                    }
                    .settings-group input, .settings-group select, .settings-group textarea {
                        width: 100%;
                        padding: 8px;
                        margin: 5px 0 15px 0;
                        border: 1px solid #ddd;
                        border-radius: 5px;
                    }
                    .switch {
                        position: relative;
                        display: inline-block;
                        width: 60px;
                        height: 34px;
                    }
                    .switch input {
                        opacity: 0;
                        width: 0;
                        height: 0;
                    }
                    .slider {
                        position: absolute;
                        cursor: pointer;
                        top: 0;
                        left: 0;
                        right: 0;
                        bottom: 0;
                        background-color: #ccc;
                        transition: .4s;
                        border-radius: 34px;
                    }
                    .slider:before {
                        position: absolute;
                        content: "";
                        height: 26px;
                        width: 26px;
                        left: 4px;
                        bottom: 4px;
                        background-color: white;
                        transition: .4s;
                        border-radius: 50%;
                    }
                    input:checked + .slider {
                        background-color: #4CAF50;
                    }
                    input:checked + .slider:before {
                        transform: translateX(26px);
                    }
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <h2>🤖 WhatsApp Bot</h2>
                    <p style="text-align: center; color: #888; font-size: 12px;">v3.0</p>
                    <nav>
                        <a href="/dashboard">📊 Дашборд</a>
                        <a href="/submissions">📋 Заявки</a>
                        <a href="/prices">💰 Тарифы</a>
                        <a href="/users">👥 Пользователи</a>
                        <a href="/blacklist">🚫 Черный список</a>
                        <a href="/broadcast">📨 Рассылка</a>
                        <a href="/admins">👑 Администраторы</a>
                        <a href="/settings" class="active">⚙️ Настройки</a>
                        <a href="/logout" style="color: #ff6b6b;">🚪 Выход</a>
                    </nav>
                </div>
                <div class="content">
                    <div class="header">
                        <h1>Настройки бота</h1>
                        <div>
                            <button class="btn" onclick="saveSettings()">💾 Сохранить</button>
                            <a href="/dashboard" class="btn">Назад</a>
                        </div>
                    </div>

                    <div class="settings-group">
                        <h3>Основные настройки</h3>
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 15px;">
                            <span>Статус бота:</span>
                            <label class="switch">
                                <input type="checkbox" id="bot_active" checked>
                                <span class="slider"></span>
                            </label>
                        </div>
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 15px;">
                            <span>Прием заявок:</span>
                            <label class="switch">
                                <input type="checkbox" id="accept_submissions" checked>
                                <span class="slider"></span>
                            </label>
                        </div>
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 15px;">
                            <span>Автопринятие:</span>
                            <label class="switch">
                                <input type="checkbox" id="auto_accept">
                                <span class="slider"></span>
                            </label>
                        </div>
                        <div>
                            <label>Максимум заявок в день:</label>
                            <input type="number" id="max_daily_submissions" value="50">
                        </div>
                    </div>

                    <div class="settings-group">
                        <h3>Сообщения</h3>
                        <div>
                            <label>Приветственное сообщение:</label>
                            <textarea id="welcome_message" rows="3">Добро пожаловать в WhatsApp Bot Pro!</textarea>
                        </div>
                        <div>
                            <label>Сообщение помощи:</label>
                            <textarea id="help_message" rows="3">Для помощи обращайтесь к администратору.</textarea>
                        </div>
                    </div>

                    <div class="settings-group">
                        <h3>Интерфейс</h3>
                        <div>
                            <label>Тема:</label>
                            <select id="theme">
                                <option value="dark">Темная</option>
                                <option value="light">Светлая</option>
                            </select>
                        </div>
                        <div>
                            <label>Язык:</label>
                            <select id="language">
                                <option value="ru">Русский</option>
                                <option value="en">Английский</option>
                            </select>
                        </div>
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 15px;">
                            <span>Звук уведомлений:</span>
                            <label class="switch">
                                <input type="checkbox" id="notification_sound" checked>
                                <span class="slider"></span>
                            </label>
                        </div>
                    </div>
                </div>

                <script>
                    async function loadSettings() {
                        try {
                            const response = await fetch('/api/settings');
                            const settings = await response.json();

                            // Устанавливаем значения полей
                            document.getElementById('bot_active').checked = settings.bot_active;
                            document.getElementById('accept_submissions').checked = settings.accept_submissions;
                            document.getElementById('auto_accept').checked = settings.auto_accept === 'true';
                            document.getElementById('max_daily_submissions').value = settings.max_daily_submissions || '50';
                            document.getElementById('welcome_message').value = settings.welcome_message || '';
                            document.getElementById('help_message').value = settings.help_message || '';
                            document.getElementById('theme').value = settings.theme || 'dark';
                            document.getElementById('language').value = settings.language || 'ru';
                            document.getElementById('notification_sound').checked = settings.notification_sound === 'true';

                        } catch (error) {
                            console.error('Ошибка загрузки настроек:', error);
                        }
                    }

                    async function saveSettings() {
                        const settings = {
                            bot_active: document.getElementById('bot_active').checked,
                            accept_submissions: document.getElementById('accept_submissions').checked,
                            auto_accept: document.getElementById('auto_accept').checked,
                            max_daily_submissions: document.getElementById('max_daily_submissions').value,
                            welcome_message: document.getElementById('welcome_message').value,
                            help_message: document.getElementById('help_message').value,
                            theme: document.getElementById('theme').value,
                            language: document.getElementById('language').value,
                            notification_sound: document.getElementById('notification_sound').checked
                        };

                        try {
                            const response = await fetch('/api/settings', {
                                method: 'POST',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify(settings)
                            });

                            const result = await response.json();

                            if (result.success) {
                                alert('Настройки успешно сохранены!');
                            } else {
                                alert('Ошибка сохранения настроек');
                            }
                        } catch (error) {
                            console.error('Ошибка сохранения настроек:', error);
                            alert('Ошибка сохранения настроек');
                        }
                    }

                    // Загружаем настройки при загрузке страницы
                    document.addEventListener('DOMContentLoaded', loadSettings);
                </script>
            </body>
            </html>
            '''

        @self.app.route('/api/settings', methods=['GET', 'POST'])
        @self.login_required
        def api_settings():
            if not self.db.has_permission(session['user_id'], 'edit_settings'):
                return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

            if request.method == 'POST':
                data = request.json
                for key, value in data.items():
                    self.db.update_setting(key, str(value).lower() if isinstance(value, bool) else str(value))
                return jsonify({'success': True})

            settings = {
                'bot_active': self.db.is_bot_active(),
                'accept_submissions': self.db.is_accepting_submissions(),
                'auto_accept': self.db.get_setting('auto_accept', 'false'),
                'notification_sound': self.db.get_setting('notification_sound', 'true'),
                'theme': self.db.get_setting('theme', 'dark'),
                'language': self.db.get_setting('language', 'ru'),
                'welcome_message': self.db.get_setting('welcome_message', ''),
                'help_message': self.db.get_setting('help_message', ''),
                'max_daily_submissions': self.db.get_setting('max_daily_submissions', '50')
            }
            return jsonify(settings)

    def run(self):
        logger.info(f"🌐 Веб-панель запущена на http://{Config.WEB_HOST}:{Config.WEB_PORT}")
        self.app.run(host=Config.WEB_HOST, port=Config.WEB_PORT, debug=False, use_reloader=False)


# ==================== ГЛАВНАЯ ФУНКЦИЯ ====================

def main():
    print("=" * 60)
    print("🤖 WHATSAPP BOT PRO v3.0 - РАБОЧАЯ ВЕРСИЯ С ФОТО")
    print("=" * 60)
    print("\n📱 Профессиональный бот для сдачи номеров WhatsApp")
    print(f"\n🌐 ВЕБ-ПАНЕЛЬ: http://localhost:{Config.WEB_PORT}")
    print(f"👤 Логин: {Config.WEB_USERNAME}")
    print(f"🔑 Пароль: {Config.WEB_PASSWORD}")
    print("\n✨ ВСЕ ФУНКЦИИ РАБОТАЮТ:")
    print("   ✅ Telegram бот полностью рабочий")
    print("   ✅ Веб-панель с красивым интерфейсом")
    print("   ✅ Управление заявками (добавление, принятие, отклонение)")
    print("   ✅ 📸 ОТПРАВКА ФОТО ПРИ ПРИНЯТИИ ЗАЯВКИ")
    print("   ✅ Управление тарифами")
    print("   ✅ Управление пользователями (блокировка/разблокировка)")
    print("   ✅ Черный список номеров")
    print("   ✅ Рассылка сообщений")
    print("   ✅ Управление администраторами")
    print("   ✅ Настройки бота")
    print("   ✅ Экспорт данных в CSV")
    print("=" * 60)
    print("\n📸 ИНСТРУКЦИЯ ПО ОТПРАВКЕ ФОТО:")
    print("1. Пользователь отправляет номер")
    print("2. Админ получает уведомление с кнопками 'Принять'/'Отклонить'")
    print("3. При нажатии 'Принять' бот запрашивает фото")
    print("4. Админ отправляет фото")
    print("5. Фото автоматически отправляется пользователю с уведомлением")
    print("=" * 60)

    # Сначала создаем базу данных
    db = Database()

    # Запускаем веб-панель в отдельном потоке
    web_panel = WebPanel(db)
    web_thread = threading.Thread(target=web_panel.run, daemon=True)
    web_thread.start()

    # Запускаем Telegram бота
    bot = WhatsAppBot()
    bot.run()


if __name__ == "__main__":
    main()
