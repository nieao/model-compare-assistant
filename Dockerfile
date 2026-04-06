FROM python:3.12-slim

WORKDIR /app

# Install dependencies
RUN pip install --no-cache-dir flask flask-cors

# Copy application files
COPY app.py test_full.html pcm_processor.js ./

# Create history directory
RUN mkdir -p history reports

EXPOSE 8100

# Environment variables for service URLs (override for Docker networking)
ENV OLLAMA_URL=http://host.docker.internal:11434/api/chat
ENV OLLAMA_BASE=http://host.docker.internal:11434
ENV ASR_URL=http://host.docker.internal:8099
ENV TTS_URL=http://host.docker.internal:8097
ENV LMSTUDIO_URL=http://host.docker.internal:1234

CMD ["python", "app.py"]
