FROM node:22-alpine AS build

WORKDIR /app/apps/web

RUN corepack enable && corepack prepare pnpm@10.33.0 --activate

COPY apps/web/package.json apps/web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY apps/web ./

ARG VITE_API_BASE=
ARG VITE_AMAP_WEB_KEY=
ARG VITE_AMAP_SECURITY_JS_CODE=
ARG VITE_AMAP_URI_SRC=arcadegent_web
ARG VITE_GLOBAL_MAP_STYLE_URL=/map-tiles/styles/liberty

ENV VITE_API_BASE=${VITE_API_BASE} \
    VITE_AMAP_WEB_KEY=${VITE_AMAP_WEB_KEY} \
    VITE_AMAP_SECURITY_JS_CODE=${VITE_AMAP_SECURITY_JS_CODE} \
    VITE_AMAP_URI_SRC=${VITE_AMAP_URI_SRC} \
    VITE_GLOBAL_MAP_STYLE_URL=${VITE_GLOBAL_MAP_STYLE_URL}

RUN pnpm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine

COPY apps/web/nginx-security-headers.inc /etc/nginx/conf.d/nginx-security-headers.inc
COPY apps/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/apps/web/dist /usr/share/nginx/html

EXPOSE 8080

CMD ["nginx", "-g", "daemon off;"]
