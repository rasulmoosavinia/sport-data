# Optional: only needed if you choose to host Sport Data on fly.io.
# The sport_data.py file itself needs NONE of this to run on your laptop -
# this Dockerfile just tells fly.io how to run that same file in the cloud.
FROM python:3.11-slim
WORKDIR /app
COPY sport_data.py .
EXPOSE 8080
CMD ["python3", "sport_data.py"]
