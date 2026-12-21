FROM python:3.12-slim
WORKDIR /py-job-k8s-training-executer
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN chmod -R a+rX /py-job-k8s-training-executer && useradd -r -u 10001 executer
USER 10001
EXPOSE 5010
CMD ["python", "app.py"]
