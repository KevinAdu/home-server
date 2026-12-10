FROM python:3.13-alpine
RUN apk add --no-cache ffmpeg
COPY relay.py /relay.py
USER nobody
EXPOSE 8080
CMD ["python3", "-u", "/relay.py"]
