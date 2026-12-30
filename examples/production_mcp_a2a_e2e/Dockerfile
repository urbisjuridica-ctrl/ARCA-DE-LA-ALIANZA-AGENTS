FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir "hekt-nova[crypto]==3.6.0"
COPY demo_e2e.py /app/demo_e2e.py

EXPOSE 8080
CMD ["python3", "-m", "hekt_nova.a2a_server", "--host", "0.0.0.0", "--port", "8080"]
