FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

EXPOSE 8000

# --debug：程式碼存檔後自動重新載入，錯誤時顯示詳細訊息（僅限開發使用）
CMD ["flask", "--app", "wsgi", "run", "--host=0.0.0.0", "--port=8000", "--debug"]
