# MCPeer 中继服务器镜像
FROM python:3.13-slim

WORKDIR /app

COPY mcpeer /app/mcpeer
COPY servers /app/servers

EXPOSE 12001

CMD ["python", "-m", "mcpeer.servers.relay", \
     "--host", "0.0.0.0", "--port", "12001"]
