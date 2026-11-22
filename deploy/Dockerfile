FROM python:3.12-slim
WORKDIR /srv/challenge
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --chown=10001:10001 app.py serve.py index.html ui.css theme.css ui.js panel.js ./
USER 10001:10001
EXPOSE 8000
CMD ["python", "app.py"]
