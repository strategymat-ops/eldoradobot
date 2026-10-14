FROM python:3.11-slim

WORKDIR /app

# Установка зависимостей
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копирование кода
COPY . .

# Создание папки для базы данных (чтобы не было ошибки при запуске)
RUN mkdir -p data

# Запуск бота
CMD ["python", "main.py"]
