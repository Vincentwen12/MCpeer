# MCPeer 信令服务器镜像
FROM python:3.13-slim

WORKDIR /app

COPY mcpeer /app/mcpeer
COPY servers /app/servers

EXPOSE 9600 9601

CMD ["python", "-m", "mcpeer.servers.signaling", \
     "--host", "0.0.0.0", "--ws", "9600", "--udp", "9600", "--probe", "9601"]
