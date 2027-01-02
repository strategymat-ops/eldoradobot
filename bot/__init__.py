# bot package
import sys
from bot import locales_clean
sys.modules['bot.locales'] = locales_clean
from bot import database_clean
sys.modules['bot.database'] = database_clean
