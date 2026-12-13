FROM local/demo@sha256:0000000000000000000000000000000000000000000000000000000000000000
USER root
RUN mkdir -p /app/work /app/output && chmod 777 /app/work /app/output
ENV NVIDIA_VISIBLE_DEVICES=void CUDA_VISIBLE_DEVICES="" NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1
COPY model_proxy.py /opt/model_proxy.py
COPY finish_research.py /opt/finish_research.py
WORKDIR /app/work
HEALTHCHECK NONE
ENTRYPOINT ["python3", "/opt/model_proxy.py"]
