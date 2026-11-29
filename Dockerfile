FROM python:3.12-slim

WORKDIR /app
COPY server.py .
COPY public ./public

# les données sont écrites ici : monte un volume pour les conserver entre déploiements
RUN mkdir -p /app/data
ENV DATA_DIR=/app/data
ENV PORT=8000
ENV PYTHONUNBUFFERED=1
EXPOSE 8000

CMD ["python", "server.py"]
