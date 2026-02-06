
import os
import json
import logging
import sqlite3
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List, Tuple
from dataclasses import dataclass, field, asdict
from collections import defaultdict, Counter
from io import BytesIO
import base64

import aiohttp
import matplotlib.pyplot as plt
import matplotlib
import numpy as np
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart, CommandObject
from aiogram.types import (
    Message, CallbackQuery, 
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
    FSInputFile, BufferedInputFile
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.enums import ParseMode
from aiogram.utils.markdown import hbold, hitalic
from aiogram.client.default import DefaultBotProperties

matplotlib.use('Agg')

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('bot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN')
OPENWEATHER_API_KEY = os.getenv('OPENWEATHER_API_KEY')
NUTRITIONIX_APP_ID = os.getenv('NUTRITIONIX_APP_ID')
NUTRITIONIX_API_KEY = os.getenv('NUTRITIONIX_API_KEY')
OPENFOODFACTS_API_URL = "https://world.openfoodfacts.org/api/v0/product/{}.json"
OPENWEATHER_URL = "http://api.openweathermap.org/data/2.5/weather"
USDA_API_KEY = os.getenv('USDA_API_KEY', '')

def init_database():
    """Инициализация базы данных SQLite"""
    conn = sqlite3.connect('fitness_bot.db', check_same_thread=False)
    cursor = conn.cursor()
    
    # Таблица пользователей
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        weight REAL,
        height REAL,
        age INTEGER,
        activity_minutes INTEGER,
        gender TEXT,
        city TEXT,
        temperature REAL,
        water_goal INTEGER,
        calorie_goal INTEGER,
        protein_goal REAL,
        fat_goal REAL,
        carbs_goal REAL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    
    # Таблица логов воды
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS water_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        amount INTEGER,
        logged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users (user_id)
    )
    ''')
    
    # Таблица логов еды
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS food_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        food_name TEXT,
        calories REAL,
        protein REAL,
        fat REAL,
        carbs REAL,
        grams REAL,
        logged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users (user_id)
    )
    ''')
    
    # Таблица логов тренировок
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS workout_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        workout_type TEXT,
        minutes INTEGER,
        calories REAL,
        logged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users (user_id)
    )
    ''')
    
    # Таблица рекомендаций
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS recommendations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        recommendation_type TEXT,
        message TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users (user_id)
    )
    ''')
    
    conn.commit()
    return conn

db_conn = init_database()

class ProfileStates(StatesGroup):
    waiting_for_weight = State()
    waiting_for_height = State()
    waiting_for_age = State()
    waiting_for_activity = State()
    waiting_for_gender = State()
    waiting_for_city = State()
    waiting_for_goal = State()

class FoodStates(StatesGroup):
    waiting_for_grams = State()
    waiting_for_custom_entry = State()

class WorkoutStates(StatesGroup):
    waiting_for_minutes = State()
    waiting_for_custom_type = State()

@dataclass
class UserData:
    """Класс для хранения данных пользователя"""
    user_id: int
    weight: Optional[float] = None
    height: Optional[float] = None
    age: Optional[int] = None
    activity_minutes: Optional[int] = None
    gender: str = "male"
    city: Optional[str] = None
    temperature: float = 20.0
    water_goal: int = 2000
    calorie_goal: int = 2000
    protein_goal: float = 0.0
    fat_goal: float = 0.0
    carbs_goal: float = 0.0
    logged_water: int = 0
    logged_calories: float = 0.0
    logged_protein: float = 0.0
    logged_fat: float = 0.0
    logged_carbs: float = 0.0
    burned_calories: float = 0.0
    food_log: list = field(default_factory=list)
    workout_log: list = field(default_factory=list)
    
    def save_to_db(self):
        """Сохранение данных пользователя в БД"""
        cursor = db_conn.cursor()
        cursor.execute('''
        INSERT OR REPLACE INTO users 
        (user_id, weight, height, age, activity_minutes, gender, city, temperature, 
         water_goal, calorie_goal, protein_goal, fat_goal, carbs_goal, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ''', (
            self.user_id, self.weight, self.height, self.age, self.activity_minutes,
            self.gender, self.city, self.temperature, self.water_goal, self.calorie_goal,
            self.protein_goal, self.fat_goal, self.carbs_goal
        ))
        db_conn.commit()
    
    def load_from_db(self):
        """Загрузка данных пользователя из БД"""
        cursor = db_conn.cursor()
        cursor.execute('SELECT * FROM users WHERE user_id = ?', (self.user_id,))
        row = cursor.fetchone()
        
        if row:
            self.weight = row[1]
            self.height = row[2]
            self.age = row[3]
            self.activity_minutes = row[4]
            self.gender = row[5]
            self.city = row[6]
            self.temperature = row[7] or 20.0
            self.water_goal = row[8] or 2000
            self.calorie_goal = row[9] or 2000
            self.protein_goal = row[10] or 0.0
            self.fat_goal = row[11] or 0.0
            self.carbs_goal = row[12] or 0.0
            
            # Загрузка сегодняшних логов
            self.load_today_logs()
    
    def load_today_logs(self):
        """Загрузка логов за сегодня"""
        cursor = db_conn.cursor()
        
        # Вода
        cursor.execute('''
        SELECT SUM(amount) FROM water_logs 
        WHERE user_id = ? AND DATE(logged_at) = DATE('now')
        ''', (self.user_id,))
        result = cursor.fetchone()
        self.logged_water = result[0] or 0 if result else 0
        
        # Еда
        cursor.execute('''
        SELECT SUM(calories), SUM(protein), SUM(fat), SUM(carbs) 
        FROM food_logs WHERE user_id = ? AND DATE(logged_at) = DATE('now')
        ''', (self.user_id,))
        result = cursor.fetchone()
        if result:
            self.logged_calories = result[0] or 0.0
            self.logged_protein = result[1] or 0.0
            self.logged_fat = result[2] or 0.0
            self.logged_carbs = result[3] or 0.0
        
        # Тренировки
        cursor.execute('''
        SELECT SUM(calories) FROM workout_logs 
        WHERE user_id = ? AND DATE(logged_at) = DATE('now')
        ''', (self.user_id,))
        result = cursor.fetchone()
        self.burned_calories = result[0] or 0.0 if result else 0.0
        
        # Загрузка детальных логов
        self.load_detailed_logs()
    
    def load_detailed_logs(self):
        """Загрузка детальных логов за сегодня"""
        cursor = db_conn.cursor()
        
        # Еда
        cursor.execute('''
        SELECT food_name, calories, protein, fat, carbs, grams, logged_at 
        FROM food_logs WHERE user_id = ? AND DATE(logged_at) = DATE('now')
        ORDER BY logged_at DESC
        ''', (self.user_id,))
        self.food_log = [
            {
                'name': row[0],
                'calories': row[1],
                'protein': row[2],
                'fat': row[3],
                'carbs': row[4],
                'grams': row[5],
                'time': row[6]
            }
            for row in cursor.fetchall()
        ]
        
        # Тренировки
        cursor.execute('''
        SELECT workout_type, minutes, calories, logged_at 
        FROM workout_logs WHERE user_id = ? AND DATE(logged_at) = DATE('now')
        ORDER BY logged_at DESC
        ''', (self.user_id,))
        self.workout_log = [
            {
                'type': row[0],
                'minutes': row[1],
                'calories': row[2],
                'time': row[3]
            }
            for row in cursor.fetchall()
        ]
    
    def calculate_water_goal(self) -> int:
        """Расчёт нормы воды"""
        if not self.weight:
            return 2000
            
        base_water = self.weight * 35  # 35 мл на кг веса
        
        # Добавка за активность
        activity_water = 0
        if self.activity_minutes:
            activity_water = (self.activity_minutes // 30) * 600  # 600 мл за 30 мин
        
        # Добавка за погоду
        weather_water = 0
        if self.temperature > 25:
            weather_water = 700
        if self.temperature > 30:
            weather_water = 1200
        
        return int(base_water + activity_water + weather_water)
    
    def calculate_calorie_goal(self) -> Tuple[int, float, float, float]:
        """Расчёт нормы калорий и БЖУ по формуле Харриса-Бенедикта"""
        if not all([self.weight, self.height, self.age]):
            return 2000, 100.0, 67.0, 250.0
            
        if self.gender == 'male':
            bmr = 88.362 + (13.397 * self.weight) + (4.799 * self.height) - (5.677 * self.age)
        else:
            bmr = 447.593 + (9.247 * self.weight) + (3.098 * self.height) - (4.330 * self.age)
        
        # Учёт активности
        activity_factors = {
            0: 1.2,
            30: 1.375,
            60: 1.55,
            90: 1.725,
            120: 1.9
        }
        
        activity_factor = 1.2
        if self.activity_minutes is not None:
            for threshold, factor in activity_factors.items():
                if self.activity_minutes >= threshold:
                    activity_factor = factor
        
        calories = int(bmr * activity_factor)
        
        # Расчет БЖУ
        protein = (calories * 0.3) / 4  # 30% от калорий, 4 ккал/г
        fat = (calories * 0.25) / 9     # 25% от калорий, 9 ккал/г
        carbs = (calories * 0.45) / 4   # 45% от калорий, 4 ккал/г
        
        return calories, protein, fat, carbs

class AdvancedFoodAPI:
    """Продвинутый класс для определения калорийности"""
    
    @staticmethod
    async def get_food_info_advanced(food_name: str) -> Dict[str, Any]:
        """Получение информации о продукте из нескольких источников"""
        results = []
        
        # 1. Nutritionix API
        if NUTRITIONIX_APP_ID and NUTRITIONIX_API_KEY:
            nutritionix_result = await AdvancedFoodAPI._query_nutritionix(food_name)
            if nutritionix_result:
                results.append(nutritionix_result)
        
        # 2. OpenFoodFacts
        openfoodfacts_result = await AdvancedFoodAPI._query_openfoodfacts(food_name)
        if openfoodfacts_result:
            results.append(openfoodfacts_result)
        
        # 3. USDA API
        if USDA_API_KEY:
            usda_result = await AdvancedFoodAPI._query_usda(food_name)
            if usda_result:
                results.append(usda_result)
        
        # 4. Локальная база популярных продуктов
        local_result = AdvancedFoodAPI._get_local_food_info(food_name)
        if local_result:
            results.append(local_result)
        
        if not results:
            return {
                'name': food_name,
                'calories': 100,
                'protein': 5.0,
                'fat': 3.0,
                'carbs': 15.0,
                'serving_size': '100g',
                'source': 'default'
            }
        
        # Усредняем значения из всех источников
        valid_calories = [r.get('calories', 0) for r in results if r.get('calories') and r['calories'] > 0]
        valid_protein = [r.get('protein', 0) for r in results if r.get('protein') and r['protein'] > 0]
        valid_fat = [r.get('fat', 0) for r in results if r.get('fat') and r['fat'] > 0]
        valid_carbs = [r.get('carbs', 0) for r in results if r.get('carbs') and r['carbs'] > 0]
        
        # Выбираем результат с наибольшим количеством данных
        best_result = max(results, key=lambda x: len([v for v in x.values() if v]))
        
        avg_calories = np.mean(valid_calories) if valid_calories else best_result.get('calories', 100)
        avg_protein = np.mean(valid_protein) if valid_protein else best_result.get('protein', 5.0)
        avg_fat = np.mean(valid_fat) if valid_fat else best_result.get('fat', 3.0)
        avg_carbs = np.mean(valid_carbs) if valid_carbs else best_result.get('carbs', 15.0)
        
        return {
            'name': best_result.get('name', food_name),
            'calories': float(avg_calories),
            'protein': float(avg_protein),
            'fat': float(avg_fat),
            'carbs': float(avg_carbs),
            'serving_size': best_result.get('serving_size', '100g'),
            'source': 'multiple_sources',
            'confidence': len(results) / 4.0  # уверенность от 0 до 1
        }
    
    @staticmethod
    async def _query_nutritionix(food_name: str) -> Optional[Dict[str, Any]]:
        """Запрос к Nutritionix API"""
        try:
            url = "https://trackapi.nutritionix.com/v2/natural/nutrients"
            headers = {
                'Content-Type': 'application/json',
                'x-app-id': NUTRITIONIX_APP_ID,
                'x-app-key': NUTRITIONIX_API_KEY
            }
            data = {"query": food_name}
            
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=data, headers=headers, timeout=10) as response:
                    if response.status == 200:
                        data = await response.json()
                        if data.get('foods'):
                            food = data['foods'][0]
                            return {
                                'name': food.get('food_name', food_name),
                                'calories': food.get('nf_calories', 0),
                                'protein': food.get('nf_protein', 0),
                                'fat': food.get('nf_total_fat', 0),
                                'carbs': food.get('nf_total_carbohydrate', 0),
                                'serving_size': f"{food.get('serving_qty', 100)}{food.get('serving_unit', 'g')}",
                                'source': 'nutritionix'
                            }
        except Exception as e:
            logger.error(f"Nutritionix API error: {e}")
        return None
    
    @staticmethod
    async def _query_openfoodfacts(food_name: str) -> Optional[Dict[str, Any]]:
        """Запрос к OpenFoodFacts API"""
        try:
            # Сначала поиск
            search_url = "https://world.openfoodfacts.org/cgi/search.pl"
            params = {
                'search_terms': food_name,
                'search_simple': 1,
                'json': 1,
                'page_size': 3
            }
            
            async with aiohttp.ClientSession() as session:
                async with session.get(search_url, params=params, timeout=10) as response:
                    if response.status == 200:
                        data = await response.json()
                        if data.get('products'):
                            # Берем продукт с наибольшим количеством данных
                            products = sorted(
                                data['products'],
                                key=lambda x: len([k for k in x.keys() if x[k]]),
                                reverse=True
                            )
                            product = products[0]
                            return {
                                'name': product.get('product_name', food_name),
                                'calories': product.get('nutriments', {}).get('energy-kcal_100g', 0),
                                'protein': product.get('nutriments', {}).get('proteins_100g', 0),
                                'fat': product.get('nutriments', {}).get('fat_100g', 0),
                                'carbs': product.get('nutriments', {}).get('carbohydrates_100g', 0),
                                'serving_size': product.get('serving_size', '100g'),
                                'source': 'openfoodfacts'
                            }
        except Exception as e:
            logger.error(f"OpenFoodFacts API error: {e}")
        return None
    
    @staticmethod
    async def _query_usda(food_name: str) -> Optional[Dict[str, Any]]:
        """Запрос к USDA API (FoodData Central)"""
        if not USDA_API_KEY:
            return None
            
        try:
            url = "https://api.nal.usda.gov/fdc/v1/foods/search"
            params = {
                'api_key': USDA_API_KEY,
                'query': food_name,
                'pageSize': 1
            }
            
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, timeout=10) as response:
                    if response.status == 200:
                        data = await response.json()
                        if data.get('foods'):
                            food = data['foods'][0]
                            nutrients = {}
                            for nutrient in food.get('foodNutrients', []):
                                if nutrient.get('nutrientName'):
                                    name = nutrient['nutrientName'].lower()
                                    if 'energy' in name or 'calorie' in name:
                                        nutrients['calories'] = nutrient.get('value', 0)
                                    elif 'protein' in name:
                                        nutrients['protein'] = nutrient.get('value', 0)
                                    elif 'total fat' in name or 'fat' in name:
                                        nutrients['fat'] = nutrient.get('value', 0)
                                    elif 'carbohydrate' in name or 'carb' in name:
                                        nutrients['carbs'] = nutrient.get('value', 0)
                            
                            return {
                                'name': food.get('description', food_name),
                                'calories': nutrients.get('calories', 0),
                                'protein': nutrients.get('protein', 0),
                                'fat': nutrients.get('fat', 0),
                                'carbs': nutrients.get('carbs', 0),
                                'serving_size': '100g',
                                'source': 'usda'
                            }
        except Exception as e:
            logger.error(f"USDA API error: {e}")
        return None
    
    @staticmethod
    def _get_local_food_info(food_name: str) -> Optional[Dict[str, Any]]:
        """Локальная база популярных продуктов с БЖУ"""
        food_db = {
            'банан': {'name': 'Банан', 'calories': 89, 'protein': 1.1, 'fat': 0.3, 'carbs': 23},
            'яблоко': {'name': 'Яблоко', 'calories': 52, 'protein': 0.3, 'fat': 0.2, 'carbs': 14},
            'куриная грудка': {'name': 'Куриная грудка', 'calories': 165, 'protein': 31, 'fat': 3.6, 'carbs': 0},
            'рис вареный': {'name': 'Рис вареный', 'calories': 130, 'protein': 2.7, 'fat': 0.3, 'carbs': 28},
            'гречка': {'name': 'Гречка вареная', 'calories': 110, 'protein': 4.0, 'fat': 1.0, 'carbs': 21},
            'творог': {'name': 'Творог 5%', 'calories': 121, 'protein': 17, 'fat': 5.0, 'carbs': 1.8},
            'яйцо': {'name': 'Яйцо куриное', 'calories': 155, 'protein': 13, 'fat': 11, 'carbs': 1.1},
            'хлеб': {'name': 'Хлеб пшеничный', 'calories': 265, 'protein': 9.0, 'fat': 3.2, 'carbs': 49},
            'овсянка': {'name': 'Овсянка', 'calories': 389, 'protein': 16.9, 'fat': 6.9, 'carbs': 66},
            'лосось': {'name': 'Лосось', 'calories': 208, 'protein': 20, 'fat': 13, 'carbs': 0},
            'авокадо': {'name': 'Авокадо', 'calories': 160, 'protein': 2.0, 'fat': 15, 'carbs': 9},
            'шпинат': {'name': 'Шпинат', 'calories': 23, 'protein': 2.9, 'fat': 0.4, 'carbs': 3.6},
        }
        
        food_lower = food_name.lower()
        for key, value in food_db.items():
            if key in food_lower:
                return {**value, 'serving_size': '100g', 'source': 'local_db'}
        return None

class WeatherAPI:
    """Класс для работы с API погоды"""
    
    @staticmethod
    async def get_temperature(city: str) -> float:
        """Получение температуры в городе"""
        if not OPENWEATHER_API_KEY:
            logger.warning("OPENWEATHER_API_KEY не установлен, используется значение по умолчанию 20.0")
            return 20.0
            
        try:
            params = {
                'q': city,
                'appid': OPENWEATHER_API_KEY,
                'units': 'metric',
                'lang': 'ru'
            }
            
            async with aiohttp.ClientSession() as session:
                async with session.get(OPENWEATHER_URL, params=params, timeout=10) as response:
                    if response.status == 200:
                        data = await response.json()
                        return data['main']['temp']
                    else:
                        logger.error(f"Ошибка получения погоды: {response.status}")
                        return 20.0
        except Exception as e:
            logger.error(f"Ошибка при получении температуры: {e}")
            return 20.0

class WorkoutCalculator:
    """Класс для расчета сожженных калорий при тренировках"""
    
    WORKOUT_COEFFICIENTS = {
        'бег': {'cal_per_min_per_kg': 0.12, 'water_ml_per_30min': 300},
        'ходьба': {'cal_per_min_per_kg': 0.05, 'water_ml_per_30min': 200},
        'силовая': {'cal_per_min_per_kg': 0.07, 'water_ml_per_30min': 250},
        'йога': {'cal_per_min_per_kg': 0.04, 'water_ml_per_30min': 150},
        'плавание': {'cal_per_min_per_kg': 0.1, 'water_ml_per_30min': 350},
        'велосипед': {'cal_per_min_per_kg': 0.08, 'water_ml_per_30min': 250},
        'кардио': {'cal_per_min_per_kg': 0.09, 'water_ml_per_30min': 300},
        'танцы': {'cal_per_min_per_kg': 0.06, 'water_ml_per_30min': 200},
        'бокс': {'cal_per_min_per_kg': 0.1, 'water_ml_per_30min': 350},
        'футбол': {'cal_per_min_per_kg': 0.09, 'water_ml_per_30min': 300},
        'теннис': {'cal_per_min_per_kg': 0.08, 'water_ml_per_30min': 250},
        'пилатес': {'cal_per_min_per_kg': 0.045, 'water_ml_per_30min': 150},
    }
    
    @staticmethod
    def calculate_burned_calories(workout_type: str, minutes: int, weight: float) -> Tuple[float, int]:
        """Расчёт сожженных калорий и дополнительной воды"""
        workout_info = WorkoutCalculator.WORKOUT_COEFFICIENTS.get(
            workout_type.lower(), 
            {'cal_per_min_per_kg': 0.07, 'water_ml_per_30min': 200}
        )
        
        calories = workout_info['cal_per_min_per_kg'] * weight * minutes
        extra_water = (minutes // 30) * workout_info['water_ml_per_30min']
        
        return calories, extra_water

class GraphGenerator:
    """Класс для генерации графиков"""
    
    @staticmethod
    def create_progress_graph(user_data: UserData) -> BytesIO:
        """Создание графика прогресса"""
        fig, axes = plt.subplots(2, 2, figsize=(12, 10))
        fig.suptitle('Детальная статистика прогресса', fontsize=16, fontweight='bold')
        
        # 1. Прогресс по воде
        water_labels = ['Выпито', 'Осталось']
        water_values = [
            user_data.logged_water,
            max(0, user_data.water_goal - user_data.logged_water)
        ]
        water_colors = ['#4CAF50', '#E0E0E0']
        
        ax1 = axes[0, 0]
        ax1.pie(water_values, labels=water_labels, colors=water_colors, autopct='%1.1f%%', startangle=90)
        ax1.set_title(f'Вода: {user_data.logged_water}/{user_data.water_goal} мл', fontsize=12)
        ax1.axis('equal')
        
        # 2. Прогресс по калориям
        calories_labels = ['Потреблено', 'Сожжено', 'Баланс']
        calories_values = [
            user_data.logged_calories,
            user_data.burned_calories,
            max(0, user_data.calorie_goal - (user_data.logged_calories - user_data.burned_calories))
        ]
        calories_colors = ['#FF9800', '#F44336', '#4CAF50']
        
        ax2 = axes[0, 1]
        bars = ax2.bar(calories_labels, calories_values, color=calories_colors)
        ax2.set_title(f'Калории: {user_data.logged_calories:.0f}/{user_data.calorie_goal} ккал', fontsize=12)
        ax2.set_ylabel('Ккал')
        
        # Добавляем значения на столбцы
        for bar in bars:
            height = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width()/2., height + 5,
                    f'{height:.0f}', ha='center', va='bottom')
        
        # 3. Распределение БЖУ
        if user_data.logged_calories > 0:
            macro_labels = ['Белки', 'Жиры', 'Углеводы']
            macro_values = [user_data.logged_protein, user_data.logged_fat, user_data.logged_carbs]
            macro_colors = ['#2196F3', '#FFC107', '#9C27B0']
            
            ax3 = axes[1, 0]
            bars = ax3.bar(macro_labels, macro_values, color=macro_colors)
            ax3.set_title('Потребление БЖУ (г)', fontsize=12)
            ax3.set_ylabel('Граммы')
            
            for bar in bars:
                height = bar.get_height()
                ax3.text(bar.get_x() + bar.get_width()/2., height + 0.5,
                        f'{height:.1f}', ha='center', va='bottom')
        else:
            axes[1, 0].text(0.5, 0.5, 'Нет данных о питании', 
                           ha='center', va='center', fontsize=12)
            axes[1, 0].set_title('Потребление БЖУ', fontsize=12)
        
        # 4. Тренировки по типам
        if user_data.workout_log:
            workout_types = {}
            for workout in user_data.workout_log:
                w_type = workout['type']
                workout_types[w_type] = workout_types.get(w_type, 0) + workout['calories']
            
            ax4 = axes[1, 1]
            if workout_types:
                types = list(workout_types.keys())
                calories = list(workout_types.values())
                colors = plt.cm.Set3(np.linspace(0, 1, len(types)))
                
                ax4.pie(calories, labels=types, colors=colors, autopct='%1.1f%%')
                ax4.set_title(f'Тренировки: {len(user_data.workout_log)} шт', fontsize=12)
                ax4.axis('equal')
            else:
                ax4.text(0.5, 0.5, 'Нет данных о тренировках', 
                        ha='center', va='center', fontsize=12)
                ax4.set_title('Тренировки', fontsize=12)
        else:
            axes[1, 1].text(0.5, 0.5, 'Нет данных о тренировках', 
                           ha='center', va='center', fontsize=12)
            axes[1, 1].set_title('Тренировки', fontsize=12)
        
        plt.tight_layout(rect=[0, 0.03, 1, 0.95])
        
        # Сохраняем в буфер
        buf = BytesIO()
        plt.savefig(buf, format='png', dpi=100, bbox_inches='tight')
        plt.close(fig)
        buf.seek(0)
        return buf
    
    @staticmethod
    def create_history_graph(user_id: int, days: int = 7) -> BytesIO:
        """Создание графика истории за несколько дней"""
        cursor = db_conn.cursor()
        
        # Получаем данные за последние N дней
        query = '''
        SELECT DATE(logged_at) as date,
               SUM(CASE WHEN amount IS NOT NULL THEN amount ELSE 0 END) as water,
               SUM(CASE WHEN calories IS NOT NULL THEN calories ELSE 0 END) as calories
        FROM (
            SELECT user_id, logged_at, amount, NULL as calories FROM water_logs
            WHERE user_id = ?
            UNION ALL
            SELECT user_id, logged_at, NULL as amount, calories FROM food_logs
            WHERE user_id = ?
        ) as logs
        WHERE DATE(logged_at) >= DATE('now', ? || ' days')
        GROUP BY DATE(logged_at)
        ORDER BY date
        '''
        
        cursor.execute(query, (user_id, user_id, f' -{days}'))
        rows = cursor.fetchall()
        
        dates = []
        water_values = []
        calorie_balance = []
        
        for row in rows:
            dates.append(row[0])
            water_values.append(row[1] or 0)
            calorie_balance.append(row[2] or 0)
        
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 8))
        
        # График воды
        if water_values:
            ax1.bar(dates, water_values, color='#2196F3', alpha=0.7)
            ax1.set_title('Потребление воды по дням', fontsize=14)
            ax1.set_ylabel('Мл')
            ax1.grid(True, alpha=0.3)
            
            cursor.execute('SELECT AVG(water_goal) FROM users WHERE user_id = ?', (user_id,))
            avg_goal = cursor.fetchone()[0] or 2000
            ax1.axhline(y=avg_goal, color='r', linestyle='--', alpha=0.5, label=f'Цель: {avg_goal:.0f} мл')
            ax1.legend()
        
        # График калорий
        if calorie_balance:
            ax2.plot(dates, calorie_balance, marker='o', color='#FF9800', linewidth=2)
            ax2.fill_between(dates, 0, calorie_balance, alpha=0.3, color='#FF9800')
            ax2.set_title('Баланс калорий по дням', fontsize=14)
            ax2.set_ylabel('Ккал')
            ax2.grid(True, alpha=0.3)
            
            ax2.axhline(y=0, color='gray', linestyle='-', alpha=0.5)
        
        plt.tight_layout()
        
        buf = BytesIO()
        plt.savefig(buf, format='png', dpi=100, bbox_inches='tight')
        plt.close(fig)
        buf.seek(0)
        return buf

class RecommendationEngine:
    """Двигатель рекомендаций"""
    
    @staticmethod
    def generate_recommendations(user_data: UserData) -> List[str]:
        """Генерация рекомендаций"""
        recommendations = []
        
        # Рекомендации по воде
        water_percentage = (user_data.logged_water / user_data.water_goal * 100) if user_data.water_goal > 0 else 0
        if water_percentage < 30:
            recommendations.append("💧 Вы сильно отстаете по воде! Выпейте стакан воды прямо сейчас.")
        elif water_percentage < 50:
            recommendations.append(f"💧 Выпейте еще {user_data.water_goal - user_data.logged_water} мл воды до конца дня")
        elif water_percentage < 80:
            recommendations.append("💧 Вы хорошо справляетесь с водным балансом!")
        
        # Рекомендации по калориям
        net_calories = user_data.logged_calories - user_data.burned_calories
        calorie_percentage = (net_calories / user_data.calorie_goal * 100) if user_data.calorie_goal > 0 else 0
        
        if calorie_percentage > 120:
            recommendations.append("⚠️ Вы значительно превысили норму калорий. Рассмотрите легкую прогулку вечером.")
        elif calorie_percentage > 100:
            recommendations.append("⚠️ Вы превысили дневную норму калорий")
        elif calorie_percentage < 50:
            recommendations.append("🍽️ Вы съели слишком мало калорий. Добавьте полезный перекус.")
        
        # Рекомендации по БЖУ
        if user_data.logged_calories > 0:
            protein_percentage = (user_data.logged_protein / user_data.protein_goal * 100) if user_data.protein_goal > 0 else 0
            if protein_percentage < 70:
                recommendations.append("🥩 Вам не хватает белка. Добавьте курицу, рыбу или творог.")
            
            fat_percentage = (user_data.logged_fat / user_data.fat_goal * 100) if user_data.fat_goal > 0 else 0
            if fat_percentage > 130:
                recommendations.append("🥑 Вы съели слишком много жиров. Выбирайте нежирные продукты.")
        
        # Рекомендации по тренировкам
        if not user_data.workout_log and user_data.activity_minutes and user_data.activity_minutes > 30:
            recommendations.append("🏃‍♂️ Сегодня хороший день для тренировки! Выберите тип: /log_workout")
        
        # Рекомендации по времени суток
        current_hour = datetime.now().hour
        if current_hour < 12 and user_data.logged_water < user_data.water_goal * 0.3:
            recommendations.append("🌅 Не забудьте выпить воду с утра для запуска метаболизма")
        elif current_hour > 18 and user_data.logged_calories < user_data.calorie_goal * 0.7:
            recommendations.append("🌙 На ужин выбирайте легкие белковые продукты")
        
        # Рекомендации по продуктам
        if len(recommendations) < 3:
            low_calorie_foods = [
                "огурец (15 ккал/100г)",
                "сельдерей (16 ккал/100г)",
                "помидор (18 ккал/100г)",
                "грибы (22 ккал/100г)",
                "капуста (25 ккал/100г)"
            ]
            recommendations.append(f"🥬 Для перекуса: {np.random.choice(low_calorie_foods)}")
        
        # Сохраняем рекомендации в БД
        for rec in recommendations:
            cursor = db_conn.cursor()
            cursor.execute('''
            INSERT INTO recommendations (user_id, recommendation_type, message)
            VALUES (?, ?, ?)
            ''', (user_data.user_id, 'auto', rec))
        db_conn.commit()
        
        return recommendations[:5]

# Middleware для логирования
class LoggingMiddleware:
    async def __call__(self, handler, event, data: dict):
        if hasattr(event, 'message') and event.message:
            user = event.message.from_user
            text = event.message.text or ""
        elif hasattr(event, 'from_user'):
            user = event.from_user
            text = event.text or ""
        else:
            user = None
            text = ""
        
        if user:
            logger.info(f"User {user.id} ({user.username}): {text}")
            
            cursor = db_conn.cursor()
            cursor.execute('''
            INSERT INTO recommendations (user_id, recommendation_type, message)
            VALUES (?, 'command', ?)
            ''', (user.id, f"Command: {text}"))
            db_conn.commit()
        
        return await handler(event, data)

bot = Bot(token=TELEGRAM_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

def create_progress_bar(percentage: float, length: int = 20) -> str:
    """Создание текстового прогресс-бара"""
    filled = int(length * percentage / 100)
    return "█" * filled + "░" * (length - filled)

def get_user_data(user_id: int) -> UserData:
    """Получение или создание данных пользователя"""
    user_data = UserData(user_id=user_id)
    user_data.load_from_db()
    return user_data

@dp.message(CommandStart())
async def cmd_start(message: Message):
    """Обработчик команды /start"""
    user = message.from_user

    welcome_text = (
        f"👋 <b>Привет, {user.first_name}!</b>\n\n"
        "Я - продвинутый бот для отслеживания водного баланса, калорий и активности.\n\n"
        f"<b>🎯 Основные функции:</b>\n"
        "• Учет воды, калорий и БЖУ\n"
        "• Графики прогресса\n"
        "• Рекомендации по питанию\n"
        "• Мульти-источники данных о продуктах\n\n"
        f"<b>📋 Команды:</b>\n"
        "/set_profile - Настроить профиль\n"
        "/log_water количество_мл - Записать воду\n"
        "/log_food продукт - Записать еду\n"
        "/log_workout тип минут - Записать тренировку\n"
        "/progress - Прогресс с графиком\n"
        "/graph_history - График за 7 дней\n"
        "/stats - Детальная статистика\n"
        "/recommend - Персональные рекомендации\n"
        "/low_calorie - Низкокалорийные продукты\n"
        "/reset_day - Сбросить день\n"
        "/help - Помощь"
    )
    
    await message.answer(welcome_text)
    
    get_user_data(user.id)

@dp.message(Command("help"))
async def cmd_help(message: Message):
    """Обработчик команды /help"""
    help_text = (
        "<b>📚 Помощь по командам:</b>\n\n"
        "<b>/set_profile</b> - Настройка профиля\n"
        "• Запрашивает: вес, рост, возраст, активность, пол, город\n\n"
        
        "<b>/log_water количество</b> - Записать выпитую воду\n"
        "Пример: /log_water 500\n\n"
        
        "<b>/log_food продукт</b> - Записать прием пищи\n"
        "Примеры: /log_food банан, /log_food куриная грудка\n"
        "• Использует 3 источника данных\n"
        "• Запрашивает количество грамм\n\n"
        
        "<b>/log_workout тип минут</b> - Записать тренировку\n"
        "Пример: /log_workout бег 30\n"
        "Типы: бег, ходьба, силовая, йога, плавание, велосипед, кардио, танцы\n\n"
        
        "<b>/progress</b> - Прогресс с графиком\n"
        "<b>/graph_history</b> - График за 7 дней\n"
        "<b>/stats</b> - Детальная статистика\n"
        "<b>/recommend</b> - Персональные рекомендации\n"
        "<b>/low_calorie</b> - Список низкокалорийных продуктов\n"
        "<b>/reset_day</b> - Сбросить данные дня\n"
        "<b>/export_data</b> - Экспорт данных\n"
    )
    await message.answer(help_text)

@dp.message(Command("set_profile"))
async def cmd_set_profile(message: Message, state: FSMContext):
    """Начало настройки профиля"""
    await message.answer(
        "<b>📝 Настройка профиля</b>\n\n"
        "Введите ваш вес в кг:"
    )
    await state.set_state(ProfileStates.waiting_for_weight)

@dp.message(ProfileStates.waiting_for_weight)
async def process_weight(message: Message, state: FSMContext):
    """Обработка веса"""
    try:
        weight = float(message.text)
        if weight <= 0 or weight > 300:
            await message.answer("Пожалуйста, введите корректный вес (1-300 кг):")
            return
        
        user_data = get_user_data(message.from_user.id)
        user_data.weight = weight
        user_data.save_to_db()
        
        await state.update_data(weight=weight)
        
        await message.answer("Введите ваш рост в см:")
        await state.set_state(ProfileStates.waiting_for_height)
    except ValueError:
        await message.answer("Пожалуйста, введите число для веса:")

@dp.message(ProfileStates.waiting_for_height)
async def process_height(message: Message, state: FSMContext):
    """Обработка роста"""
    try:
        height = float(message.text)
        if height <= 0 or height > 250:
            await message.answer("Пожалуйста, введите корректный рост (50-250 см):")
            return
        
        user_data = get_user_data(message.from_user.id)
        user_data.height = height
        user_data.save_to_db()
        
        await state.update_data(height=height)
        
        await message.answer("Введите ваш возраст:")
        await state.set_state(ProfileStates.waiting_for_age)
    except ValueError:
        await message.answer("Пожалуйста, введите число для роста:")

@dp.message(ProfileStates.waiting_for_age)
async def process_age(message: Message, state: FSMContext):
    """Обработка возраста"""
    try:
        age = int(message.text)
        if age <= 0 or age > 120:
            await message.answer("Пожалуйста, введите корректный возраст (1-120 лет):")
            return
        
        user_data = get_user_data(message.from_user.id)
        user_data.age = age
        user_data.save_to_db()
        
        await state.update_data(age=age)
        
        await message.answer(
            "Сколько минут физической активности у вас в день?\n"
            "(включая тренировки, ходьбу и т.д.):"
        )
        await state.set_state(ProfileStates.waiting_for_activity)
    except ValueError:
        await message.answer("Пожалуйста, введите число для возраста:")

@dp.message(ProfileStates.waiting_for_activity)
async def process_activity(message: Message, state: FSMContext):
    """Обработка активности"""
    try:
        activity = int(message.text)
        if activity < 0 or activity > 1000:
            await message.answer("Пожалуйста, введите корректное время активности (0-1000 минут):")
            return
        
        user_data = get_user_data(message.from_user.id)
        user_data.activity_minutes = activity
        user_data.save_to_db()
        
        await state.update_data(activity_minutes=activity)
        
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="Мужской", callback_data="gender_male"),
                    InlineKeyboardButton(text="Женский", callback_data="gender_female")
                ]
            ]
        )
        
        await message.answer(
            "Выберите ваш пол:",
            reply_markup=keyboard
        )
        await state.set_state(ProfileStates.waiting_for_gender)
    except ValueError:
        await message.answer("Пожалуйста, введите число для времени активности:")

@dp.callback_query(F.data.startswith("gender_"), ProfileStates.waiting_for_gender)
async def process_gender(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора пола"""
    gender = callback.data.split("_")[1]
    
    user_data = get_user_data(callback.from_user.id)
    user_data.gender = gender
    user_data.save_to_db()
    
    await state.update_data(gender=gender)
    
    await callback.message.edit_text(
        f"Пол сохранен: {'Мужской' if gender == 'male' else 'Женский'}\n\n"
        "Введите ваш город для учета погоды:"
    )
    await state.set_state(ProfileStates.waiting_for_city)
    await callback.answer()

@dp.message(ProfileStates.waiting_for_city)
async def process_city(message: Message, state: FSMContext):
    """Обработка города"""
    city = message.text
    
    data = await state.get_data()
    user_data = get_user_data(message.from_user.id)
    
    user_data.weight = data.get('weight')
    user_data.height = data.get('height')
    user_data.age = data.get('age')
    user_data.activity_minutes = data.get('activity_minutes')
    user_data.gender = data.get('gender', 'male')
    user_data.city = city
    
    user_data.temperature = await WeatherAPI.get_temperature(city)
    
    user_data.water_goal = user_data.calculate_water_goal()
    calories, protein, fat, carbs = user_data.calculate_calorie_goal()
    user_data.calorie_goal = calories
    user_data.protein_goal = protein
    user_data.fat_goal = fat
    user_data.carbs_goal = carbs
    
    user_data.save_to_db()
    
    completion_text = (
        f"<b>✅ Профиль сохранен!</b>\n\n"
        f"<b>📊 Ваши данные:</b>\n"
        f"• Вес: {user_data.weight} кг\n"
        f"• Рост: {user_data.height} см\n"
        f"• Возраст: {user_data.age} лет\n"
        f"• Активность: {user_data.activity_minutes} мин/день\n"
        f"• Город: {city}\n"
        f"• Температура: {user_data.temperature:.1f}°C\n"
        f"• Пол: {'Мужской' if user_data.gender == 'male' else 'Женский'}\n\n"
        f"<b>🎯 Ваши дневные цели:</b>\n"
        f"• Вода: {user_data.water_goal} мл\n"
        f"• Калории: {user_data.calorie_goal} ккал\n"
        f"• Белки: {user_data.protein_goal:.1f} г\n"
        f"• Жиры: {user_data.fat_goal:.1f} г\n"
        f"• Углеводы: {user_data.carbs_goal:.1f} г\n\n"
        f"Теперь вы можете использовать все функции бота!"
    )
    
    await message.answer(completion_text)
    await state.clear()

@dp.message(Command("log_water"))
async def cmd_log_water(message: Message, command: CommandObject):
    """Логирование выпитой воды"""
    user_data = get_user_data(message.from_user.id)
    
    if not user_data.weight:
        await message.answer("Пожалуйста, сначала настройте профиль командой /set_profile")
        return
    
    args = command.args
    
    if not args:
        await message.answer("Использование: /log_water количество_в_мл\nПример: /log_water 500")
        return
    
    try:
        water_amount = int(args.split()[0])
        if water_amount <= 0:
            await message.answer("Пожалуйста, введите положительное число")
            return
        
        cursor = db_conn.cursor()
        cursor.execute('''
        INSERT INTO water_logs (user_id, amount) VALUES (?, ?)
        ''', (user_data.user_id, water_amount))
        db_conn.commit()
        
        user_data.logged_water += water_amount
        
        remaining = max(0, user_data.water_goal - user_data.logged_water)
        percentage = min(100, (user_data.logged_water / user_data.water_goal) * 100) if user_data.water_goal > 0 else 0
        
        progress_bar = create_progress_bar(percentage)
        
        response_text = (
            f"<b>💧 Записано:</b> {water_amount} мл воды\n\n"
            f"<b>📊 Прогресс по воде:</b>\n"
            f"{progress_bar} {percentage:.1f}%\n"
            f"Выпито: {user_data.logged_water} / {user_data.water_goal} мл\n"
            f"Осталось: {remaining} мл"
        )
        
        await message.answer(response_text)
        
    except (ValueError, IndexError):
        await message.answer("Пожалуйста, введите число (например: 500)")

@dp.message(Command("log_food"))
async def cmd_log_food(message: Message, command: CommandObject, state: FSMContext):
    """Логирование приема пищи"""
    user_data = get_user_data(message.from_user.id)
    
    if not user_data.weight:
        await message.answer("Пожалуйста, сначала настройте профиль командой /set_profile")
        return
    
    args = command.args
    
    if not args:
        await message.answer("Использование: /log_food название_продукта\nПример: /log_food банан")
        return
    
    food_name = args
    
    await message.answer("🔍 Ищу информацию о продукте в нескольких базах данных...")
    food_info = await AdvancedFoodAPI.get_food_info_advanced(food_name)
    
    await state.update_data(current_food=food_info)
    
    source_info = f" (источник: {food_info.get('source', 'неизвестен')})"
    if food_info.get('confidence'):
        source_info += f", точность: {food_info['confidence']*100:.0f}%"
    
    response_text = (
        f"<b>🍎 Найден продукт:</b> {food_info['name']}{source_info}\n\n"
        f"<b>📊 Пищевая ценность на 100г:</b>\n"
        f"• Калории: {food_info['calories']:.1f} ккал\n"
        f"• Белки: {food_info.get('protein', '?')} г\n"
        f"• Жиры: {food_info.get('fat', '?')} г\n"
        f"• Углеводы: {food_info.get('carbs', '?')} г\n\n"
        f"Сколько грамм вы съели? (введите число):"
    )
    
    await message.answer(response_text)
    await state.set_state(FoodStates.waiting_for_grams)

@dp.message(FoodStates.waiting_for_grams)
async def process_food_grams(message: Message, state: FSMContext):
    """Обработка ввода граммов для пищи"""
    try:
        grams = float(message.text)
        if grams <= 0:
            await message.answer("Пожалуйста, введите положительное число грамм:")
            return
        
        data = await state.get_data()
        food_info = data.get('current_food')
        
        if not food_info:
            await message.answer("Произошла ошибка. Попробуйте снова: /log_food продукт")
            await state.clear()
            return
        
        calories = (food_info['calories'] * grams) / 100
        protein = (food_info.get('protein', 0) * grams) / 100
        fat = (food_info.get('fat', 0) * grams) / 100
        carbs = (food_info.get('carbs', 0) * grams) / 100
        
        cursor = db_conn.cursor()
        cursor.execute('''
        INSERT INTO food_logs (user_id, food_name, calories, protein, fat, carbs, grams)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            message.from_user.id,
            food_info['name'],
            calories,
            protein,
            fat,
            carbs,
            grams
        ))
        db_conn.commit()
        
        user_data = get_user_data(message.from_user.id)
        user_data.load_today_logs()
        
        remaining = max(0, user_data.calorie_goal - (user_data.logged_calories - user_data.burned_calories))
        
        response_text = (
            f"<b>✅ Записано:</b> {food_info['name']}\n"
            f"• Количество: {grams}г\n"
            f"• Калории: {calories:.1f} ккал\n"
            f"• Белки: {protein:.1f} г\n"
            f"• Жиры: {fat:.1f} г\n"
            f"• Углеводы: {carbs:.1f} г\n\n"
            f"<b>📊 Калории сегодня:</b>\n"
            f"• Потреблено: {user_data.logged_calories:.1f} ккал\n"
            f"• Сожжено: {user_data.burned_calories:.1f} ккал\n"
            f"• Баланс: {user_data.logged_calories - user_data.burned_calories:.1f} ккал\n"
            f"• Осталось до цели: {remaining:.1f} ккал"
        )
        
        await message.answer(response_text)
        await state.clear()
        
    except ValueError:
        await message.answer("Пожалуйста, введите число для граммов:")

@dp.message(Command("log_workout"))
async def cmd_log_workout(message: Message, command: CommandObject):
    """Логирование тренировки"""
    user_data = get_user_data(message.from_user.id)
    
    if not user_data.weight:
        await message.answer("Пожалуйста, сначала настройте профиль командой /set_profile")
        return
    
    args = command.args
    
    if not args:
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="Бег", callback_data="workout_бег"),
                    InlineKeyboardButton(text="Ходьба", callback_data="workout_ходьба"),
                    InlineKeyboardButton(text="Силовая", callback_data="workout_силовая")
                ],
                [
                    InlineKeyboardButton(text="Йога", callback_data="workout_йога"),
                    InlineKeyboardButton(text="Плавание", callback_data="workout_плавание"),
                    InlineKeyboardButton(text="Велосипед", callback_data="workout_велосипед")
                ],
                [
                    InlineKeyboardButton(text="Кардио", callback_data="workout_кардио"),
                    InlineKeyboardButton(text="Танцы", callback_data="workout_танцы"),
                    InlineKeyboardButton(text="Другой...", callback_data="workout_custom")
                ]
            ]
        )
        
        await message.answer(
            f"<b>🏃‍♂️ Выберите тип тренировки:</b>",
            reply_markup=keyboard
        )
        return
    
    parts = args.split()
    if len(parts) < 2:
        await message.answer(
            f"<b>Использование:</b> /log_workout тип минут\n"
            f"<b>Пример:</b> /log_workout бег 30\n\n"
            f"<b>Доступные типы:</b> бег, ходьба, силовая, йога, плавание, велосипед, кардио, танцы, бокс"
        )
        return
    
    workout_type = parts[0]
    
    try:
        minutes = int(parts[1])
        if minutes <= 0:
            await message.answer("Пожалуйста, введите положительное число минут")
            return
        
        burned_calories, extra_water = WorkoutCalculator.calculate_burned_calories(
            workout_type, minutes, user_data.weight
        )
        
        cursor = db_conn.cursor()
        cursor.execute('''
        INSERT INTO workout_logs (user_id, workout_type, minutes, calories)
        VALUES (?, ?, ?, ?)
        ''', (user_data.user_id, workout_type, minutes, burned_calories))
        db_conn.commit()
        
        user_data.load_today_logs()
        
        net_calories = user_data.logged_calories - user_data.burned_calories
        
        response_text = (
            f"<b>🏃‍♂️ Тренировка записана!</b>\n\n"
            f"• Тип: {workout_type}\n"
            f"• Время: {minutes} минут\n"
            f"• Сожжено: {burned_calories:.1f} ккал\n"
            f"• Всего сожжено сегодня: {user_data.burned_calories:.1f} ккал\n\n"
        )
        
        if extra_water > 0:
            response_text += f"💧 <b>Рекомендуется выпить дополнительно</b> {extra_water} мл воды\n\n"
        
        response_text += (
            f"<b>📊 Баланс калорий:</b>\n"
            f"Потреблено: {user_data.logged_calories:.1f} ккал\n"
            f"Сожжено: {user_data.burned_calories:.1f} ккал\n"
            f"Баланс: {net_calories:.1f} ккал"
        )
        
        await message.answer(response_text)
        
    except (ValueError, IndexError):
        await message.answer("Пожалуйста, введите число для минут")

@dp.callback_query(F.data.startswith("workout_"))
async def process_workout_callback(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора типа тренировки"""
    workout_type = callback.data.split("_", 1)[1]
    
    if workout_type == "custom":
        await callback.message.answer("Введите тип тренировки:")
        await state.set_state(WorkoutStates.waiting_for_custom_type)
    else:
        await state.update_data(workout_type=workout_type)
        await callback.message.answer(f"Выбран тип: {workout_type}\n\nВведите продолжительность в минутах:")
        await state.set_state(WorkoutStates.waiting_for_minutes)
    
    await callback.answer()

@dp.message(WorkoutStates.waiting_for_custom_type)
async def process_custom_workout_type(message: Message, state: FSMContext):
    """Обработка ввода кастомного типа тренировки"""
    await state.update_data(workout_type=message.text)
    await message.answer(f"Выбран тип: {message.text}\n\nВведите продолжительность в минуты:")
    await state.set_state(WorkoutStates.waiting_for_minutes)

@dp.message(WorkoutStates.waiting_for_minutes)
async def process_workout_minutes(message: Message, state: FSMContext):
    """Обработка ввода минут тренировки"""
    try:
        minutes = int(message.text)
        if minutes <= 0:
            await message.answer("Пожалуйста, введите положительное число минут:")
            return
        
        data = await state.get_data()
        workout_type = data.get('workout_type')
        
        if not workout_type:
            await message.answer("Ошибка. Попробуйте снова: /log_workout")
            await state.clear()
            return
        
        user_data = get_user_data(message.from_user.id)
        
        burned_calories, extra_water = WorkoutCalculator.calculate_burned_calories(
            workout_type, minutes, user_data.weight
        )
        
        cursor = db_conn.cursor()
        cursor.execute('''
        INSERT INTO workout_logs (user_id, workout_type, minutes, calories)
        VALUES (?, ?, ?, ?)
        ''', (user_data.user_id, workout_type, minutes, burned_calories))
        db_conn.commit()
        
        user_data.load_today_logs()
        
        net_calories = user_data.logged_calories - user_data.burned_calories
        
        response_text = (
            f"<b>🏃‍♂️ Тренировка записана!</b>\n\n"
            f"• Тип: {workout_type}\n"
            f"• Время: {minutes} минут\n"
            f"• Сожжено: {burned_calories:.1f} ккал\n"
            f"• Всего сожжено сегодня: {user_data.burned_calories:.1f} ккал\n\n"
        )
        
        if extra_water > 0:
            response_text += f"💧 <b>Рекомендуется выпить дополнительно</b> {extra_water} мл воды\n\n"
        
        response_text += (
            f"<b>📊 Баланс калорий:</b>\n"
            f"Потреблено: {user_data.logged_calories:.1f} ккал\n"
            f"Сожжено: {user_data.burned_calories:.1f} ккал\n"
            f"Баланс: {net_calories:.1f} ккал"
        )
        
        await message.answer(response_text)
        await state.clear()
        
    except ValueError:
        await message.answer("Пожалуйста, введите число для минут:")

@dp.message(Command("progress"))
async def cmd_progress(message: Message):
    """Прогресс с графиком"""
    user_data = get_user_data(message.from_user.id)
    
    if not user_data.weight:
        await message.answer("Пожалуйста, сначала настройте профиль командой /set_profile")
        return
    
    graph_buffer = GraphGenerator.create_progress_graph(user_data)
    
    water_percentage = (user_data.logged_water / user_data.water_goal * 100) if user_data.water_goal > 0 else 0
    net_calories = user_data.logged_calories - user_data.burned_calories
    calorie_percentage = (net_calories / user_data.calorie_goal * 100) if user_data.calorie_goal > 0 else 0
    
    water_bar = create_progress_bar(water_percentage)
    calorie_bar = create_progress_bar(calorie_percentage)
    
    text_report = (
        f"<b>📊 Прогресс на {datetime.now().strftime('%d.%m.%Y')}</b>\n\n"
        
        f"<b>💧 Вода:</b>\n"
        f"{water_bar} {water_percentage:.1f}%\n"
        f"Выпито: {user_data.logged_water} / {user_data.water_goal} мл\n\n"
        
        f"<b>🔥 Калории:</b>\n"
        f"{calorie_bar} {calorie_percentage:.1f}%\n"
        f"Потреблено: {user_data.logged_calories:.1f} ккал\n"
        f"Сожжено: {user_data.burned_calories:.1f} ккал\n"
        f"Баланс: {net_calories:.1f} / {user_data.calorie_goal} ккал\n\n"
    )
    
    if user_data.logged_calories > 0:
        text_report += f"<b>🍎 БЖУ сегодня:</b>\n"
        protein_percentage = (user_data.logged_protein/user_data.protein_goal*100) if user_data.protein_goal > 0 else 0
        fat_percentage = (user_data.logged_fat/user_data.fat_goal*100) if user_data.fat_goal > 0 else 0
        carbs_percentage = (user_data.logged_carbs/user_data.carbs_goal*100) if user_data.carbs_goal > 0 else 0
        
        text_report += f"• Белки: {user_data.logged_protein:.1f} / {user_data.protein_goal:.1f} г ({protein_percentage:.1f}%)\n"
        text_report += f"• Жиры: {user_data.logged_fat:.1f} / {user_data.fat_goal:.1f} г ({fat_percentage:.1f}%)\n"
        text_report += f"• Углеводы: {user_data.logged_carbs:.1f} / {user_data.carbs_goal:.1f} г ({carbs_percentage:.1f}%)\n\n"
    
    await message.answer_photo(
        BufferedInputFile(graph_buffer.getvalue(), filename="progress.png"),
        caption=text_report
    )

@dp.message(Command("graph_history"))
async def cmd_graph_history(message: Message):
    """График истории за 7 дней"""
    user_data = get_user_data(message.from_user.id)
    
    if not user_data.weight:
        await message.answer("Пожалуйста, сначала настройте профиль командой /set_profile")
        return
    
    await message.answer("📈 Генерирую график истории за 7 дней...")
    graph_buffer = GraphGenerator.create_history_graph(user_data.user_id, days=7)
    
    await message.answer_photo(
        BufferedInputFile(graph_buffer.getvalue(), filename="history.png"),
        caption=f"<b>📈 История за 7 дней</b>\n\n"
                "График показывает вашу активность за последнюю неделю.\n"
                "Верхний график: потребление воды\n"
                "Нижний график: баланс калорий (потреблено - сожжено)"
    )

@dp.message(Command("stats"))
async def cmd_stats(message: Message):
    """Детальная статистика"""
    user_data = get_user_data(message.from_user.id)
    
    if not user_data.weight:
        await message.answer("Пожалуйста, сначала настройте профиль командой /set_profile")
        return
    
    from collections import Counter
    
    cursor = db_conn.cursor()
    
    cursor.execute('''
    SELECT COUNT(*), SUM(calories), AVG(calories), 
           SUM(protein), SUM(fat), SUM(carbs)
    FROM food_logs 
    WHERE user_id = ? AND DATE(logged_at) = DATE('now')
    ''', (user_data.user_id,))
    food_stats = cursor.fetchone()
    
    cursor.execute('''
    SELECT COUNT(*), SUM(minutes), SUM(calories), AVG(calories)
    FROM workout_logs 
    WHERE user_id = ? AND DATE(logged_at) = DATE('now')
    ''', (user_data.user_id,))
    workout_stats = cursor.fetchone()
    
    cursor.execute('''
    SELECT food_name, COUNT(*) as count
    FROM food_logs 
    WHERE user_id = ?
    GROUP BY food_name 
    ORDER BY count DESC 
    LIMIT 5
    ''', (user_data.user_id,))
    top_foods = cursor.fetchall()
    
    cursor.execute('''
    SELECT workout_type, COUNT(*) as count
    FROM workout_logs 
    WHERE user_id = ?
    GROUP BY workout_type 
    ORDER BY count DESC 
    LIMIT 5
    ''', (user_data.user_id,))
    top_workouts = cursor.fetchall()
    
    stats_text = (
        f"<b>📈 Детальная статистика</b>\n\n"
        
        f"<b>👤 Профиль:</b>\n"
        f"• Вес: {user_data.weight} кг\n"
        f"• Рост: {user_data.height} см\n"
        f"• Возраст: {user_data.age} лет\n"
        f"• Активность: {user_data.activity_minutes} мин/день\n"
        f"• Город: {user_data.city or 'Не указан'}\n"
        f"• Пол: {'Мужской' if user_data.gender == 'male' else 'Женский'}\n\n"
        
        f"<b>🎯 Цели:</b>\n"
        f"• Вода: {user_data.water_goal} мл/день\n"
        f"• Калории: {user_data.calorie_goal} ккал/день\n"
        f"• Белки: {user_data.protein_goal:.1f} г/день\n"
        f"• Жиры: {user_data.fat_goal:.1f} г/день\n"
        f"• Углеводы: {user_data.carbs_goal:.1f} г/день\n\n"
        
        f"<b>📊 Сегодня:</b>\n"
        f"• Вода: {user_data.logged_water}/{user_data.water_goal} мл "
        f"({(user_data.logged_water/user_data.water_goal*100):.1f}%)\n"
        f"• Калории: {user_data.logged_calories:.1f}/{user_data.calorie_goal} ккал "
        f"({(user_data.logged_calories/user_data.calorie_goal*100):.1f}%)\n"
        f"• Сожжено: {user_data.burned_calories:.1f} ккал\n"
        f"• Баланс: {user_data.logged_calories - user_data.burned_calories:.1f} ккал\n\n"
    )
    
    if food_stats and food_stats[0] and food_stats[0] > 0:
        stats_text += f"<b>🍎 Приемы пищи сегодня:</b>\n"
        stats_text += f"• Количество: {food_stats[0]}\n"
        stats_text += f"• Всего калорий: {food_stats[1]:.1f} ккал\n"
        stats_text += f"• Среднее за прием: {food_stats[2]:.1f} ккал\n"
        stats_text += f"• Белки: {food_stats[3]:.1f} г\n"
        stats_text += f"• Жиры: {food_stats[4]:.1f} г\n"
        stats_text += f"• Углеводы: {food_stats[5]:.1f} г\n\n"
    
    if workout_stats and workout_stats[0] and workout_stats[0] > 0:
        stats_text += f"<b>🏃‍♂️ Тренировки сегодня:</b>\n"
        stats_text += f"• Количество: {workout_stats[0]}\n"
        stats_text += f"• Всего минут: {workout_stats[1]}\n"
        stats_text += f"• Всего калорий: {workout_stats[2]:.1f}\n"
        stats_text += f"• Среднее за тренировку: {workout_stats[3]:.1f} ккал\n\n"
    
    if top_foods:
        stats_text += f"<b>🏆 Самые частые продукты:</b>\n"
        for food, count in top_foods:
            stats_text += f"• {food}: {count} раз\n"
        stats_text += "\n"
    
    if top_workouts:
        stats_text += f"<b>🏆 Самые частые тренировки:</b>\n"
        for workout, count in top_workouts:
            stats_text += f"• {workout}: {count} раз\n"
    
    await message.answer(stats_text)

@dp.message(Command("recommend"))
async def cmd_recommend(message: Message):
    """Персональные рекомендации"""
    user_data = get_user_data(message.from_user.id)
    
    if not user_data.weight:
        await message.answer("Пожалуйста, сначала настройте профиль командой /set_profile")
        return
    
    recommendations = RecommendationEngine.generate_recommendations(user_data)
    
    if not recommendations:
        recommendations = [
            "🎯 Вы отлично справляетесь! Продолжайте в том же духе.",
            "💧 Не забывайте пить воду регулярно в течение дня.",
            "🍎 Старайтесь есть разнообразную пищу для получения всех питательных веществ.",
            "🏃‍♂️ Регулярные тренировки помогут достичь ваших целей быстрее."
        ]
    
    recommendations_text = "\n".join([f"• {rec}" for rec in recommendations])
    
    response_text = (
        f"<b>💡 Персональные рекомендации</b>\n\n"
        f"{recommendations_text}\n\n"
        f"<i>Рекомендации обновляются в реальном времени на основе вашей активности.</i>"
    )
    
    await message.answer(response_text)

@dp.message(Command("low_calorie"))
async def cmd_low_calorie(message: Message):
    """Список низкокалорийных продуктов"""
    low_calorie_foods = [
        ("Огурец", 15, "Отличный источник воды, содержит антиоксиданты"),
        ("Сельдерей", 16, "Богат клетчаткой, помогает пищеварению"),
        ("Помидор", 18, "Источник ликопина и витамина C"),
        ("Грибы", 22, "Содержат белок и витамин D"),
        ("Капуста", 25, "Богата витамином K и клетчаткой"),
        ("Цветная капуста", 25, "Низкокалорийная альтернатива рису или картофелю"),
        ("Брокколи", 34, "Содержит витамин C, K и клетчатку"),
        ("Шпинат", 23, "Богат железом и витаминами"),
        ("Спаржа", 20, "Источник фолиевой кислоты"),
        ("Болгарский перец", 31, "Содержит витамин C и антиоксиданты"),
        ("Кабачок", 17, "Низкокалорийный, можно жарить, тушить или запекать"),
        ("Редис", 16, "Острый вкус, содержит витамин C"),
        ("Салат айсберг", 14, "Хрустящий и освежающий"),
        ("Арбуз", 30, "Содержит ликопин и много воды"),
        ("Клубника", 32, "Богата витамином C и антиоксидантами")
    ]
    
    response_text = f"<b>🥬 Низкокалорийные продукты (на 100г):</b>\n\n"
    
    for food, calories, description in low_calorie_foods:
        response_text += f"<b>{food}</b> - {calories} ккал\n{description}\n\n"
    
    response_text += (
        f"<i>💡 Совет:</i> Эти продукты можно использовать для перекусов "
        f"или добавления объема к основным блюдам без лишних калорий."
    )
    
    await message.answer(response_text)

@dp.message(Command("reset_day"))
async def cmd_reset_day(message: Message):
    """Сброс данных дня"""
    user_data = get_user_data(message.from_user.id)
    
    cursor = db_conn.cursor()
    
    cursor.execute('''
    DELETE FROM water_logs 
    WHERE user_id = ? AND DATE(logged_at) = DATE('now')
    ''', (user_data.user_id,))
    
    cursor.execute('''
    DELETE FROM food_logs 
    WHERE user_id = ? AND DATE(logged_at) = DATE('now')
    ''', (user_data.user_id,))
    
    cursor.execute('''
    DELETE FROM workout_logs 
    WHERE user_id = ? AND DATE(logged_at) = DATE('now')
    ''', (user_data.user_id,))
    
    db_conn.commit()
    
    user_data.load_today_logs()
    
    await message.answer(
        f"<b>✅ Данные дня сброшены!</b>\n\n"
        "Вы можете начать новый день с чистого листа.\n\n"
        f"<b>Не забудьте:</b>\n"
        "• Выпить воды утром (/log_water)\n"
        "• Записать завтрак (/log_food)\n"
        "• Запланировать активность на день\n\n"
        f"<i>Для проверки прогресса используйте /progress</i>"
    )

@dp.message(Command("export_data"))
async def cmd_export_data(message: Message):
    """Экспорт данных пользователя"""
    user_data = get_user_data(message.from_user.id)
    
    if not user_data.weight:
        await message.answer("Пожалуйста, сначала настройте профиль командой /set_profile")
        return
    
    cursor = db_conn.cursor()
    
    cursor.execute('SELECT * FROM users WHERE user_id = ?', (user_data.user_id,))
    profile_data = cursor.fetchone()
    
    cursor.execute('''
    SELECT DATE(logged_at) as date, SUM(amount) as total_water
    FROM water_logs WHERE user_id = ?
    GROUP BY DATE(logged_at) ORDER BY date DESC LIMIT 30
    ''', (user_data.user_id,))
    water_history = cursor.fetchall()
    
    cursor.execute('''
    SELECT DATE(logged_at) as date, 
           SUM(calories) as total_calories,
           SUM(protein) as total_protein,
           SUM(fat) as total_fat,
           SUM(carbs) as total_carbs
    FROM food_logs WHERE user_id = ?
    GROUP BY DATE(logged_at) ORDER BY date DESC LIMIT 30
    ''', (user_data.user_id,))
    food_history = cursor.fetchall()
    
    cursor.execute('''
    SELECT DATE(logged_at) as date, 
           SUM(calories) as total_calories,
           SUM(minutes) as total_minutes
    FROM workout_logs WHERE user_id = ?
    GROUP BY DATE(logged_at) ORDER BY date DESC LIMIT 30
    ''', (user_data.user_id,))
    workout_history = cursor.fetchall()
    
    export_data = {
        'user_id': user_data.user_id,
        'export_date': datetime.now().isoformat(),
        'profile': {
            'weight': user_data.weight,
            'height': user_data.height,
            'age': user_data.age,
            'activity_minutes': user_data.activity_minutes,
            'gender': user_data.gender,
            'city': user_data.city,
            'goals': {
                'water': user_data.water_goal,
                'calories': user_data.calorie_goal,
                'protein': user_data.protein_goal,
                'fat': user_data.fat_goal,
                'carbs': user_data.carbs_goal
            }
        },
        'water_history': [
            {'date': date, 'total_water': total}
            for date, total in water_history
        ],
        'food_history': [
            {
                'date': date,
                'total_calories': calories,
                'total_protein': protein,
                'total_fat': fat,
                'total_carbs': carbs
            }
            for date, calories, protein, fat, carbs in food_history
        ],
        'workout_history': [
            {
                'date': date,
                'total_calories': calories,
                'total_minutes': minutes
            }
            for date, calories, minutes in workout_history
        ]
    }
    
    filename = f"export_{user_data.user_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(export_data, f, ensure_ascii=False, indent=2)
    
    await message.answer_document(
        FSInputFile(filename),
        caption=f"<b>📁 Экспорт данных</b>\n\n"
                "Ваши данные успешно экспортированы в формате JSON.\n"
                "Файл содержит:\n"
                "• Профиль и цели\n"
                "• Историю воды (30 дней)\n"
                "• Историю питания (30 дней)\n"
                "• Историю тренировок (30 дней)"
    )
    
    import os
    if os.path.exists(filename):
        os.remove(filename)

async def main():
    """Главная функция запуска бота"""
    logger.info("Бот запускается...")    
    dp.update.middleware(LoggingMiddleware())    
    await bot.delete_webhook(drop_pending_updates=True)    
    await dp.start_polling(bot)

if __name__ == "__main__":
    import asyncio
    
    if not TELEGRAM_TOKEN:
        logger.error("TELEGRAM_TOKEN не установлен. Проверьте .env файл")
        exit(1)
    
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Бот остановлен пользователем")
    except Exception as e:
        logger.error(f"Ошибка при запуске бота: {e}")
