FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html tsconfig.json vite.config.ts ./
COPY src ./src
RUN npm run build

FROM httpd:2.4-alpine
COPY --from=build /app/dist/ /usr/local/apache2/htdocs/
COPY httpd-spa.conf /usr/local/apache2/conf/extra/writing-tutor.conf
RUN printf '\nInclude conf/extra/writing-tutor.conf\n' >> /usr/local/apache2/conf/httpd.conf
