FROM node:22-alpine

WORKDIR /app

# Enable file watching on Docker Desktop
ENV CHOKIDAR_USEPOLLING=true

COPY package*.json ./

RUN npm ci

COPY . .

EXPOSE 5173

CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]