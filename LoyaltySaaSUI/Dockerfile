FROM node:22-alpine

WORKDIR /app

# Enable file watching on Docker Desktop
ENV CHOKIDAR_USEPOLLING=true

COPY package*.json ./

RUN npm ci

COPY . .

EXPOSE 5173

HEALTHCHECK --interval=5s --timeout=4s --start-period=15s --retries=5 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:5173/@vite/client').then(r => { if (!r.ok) process.exitCode = 1 }).catch(() => { process.exitCode = 1 })"]

CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
