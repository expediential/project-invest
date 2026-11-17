FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY pyproject.toml README.md LICENSE THIRD_PARTY_NOTICES.md ./
COPY licenses ./licenses
COPY src ./src

RUN pip install --upgrade pip && pip install .

EXPOSE 8000

CMD ["python", "-m", "project_invest", "api", "--host", "0.0.0.0", "--port", "8000"]
