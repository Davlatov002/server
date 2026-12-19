# FlowLink uchun nginx: sozlama image ichida (hostdagi nginx'ga tegmaydi).
FROM nginx:stable-alpine
LABEL uz.flowlink.project="flowlink"
COPY flowlink.conf /etc/nginx/conf.d/default.conf
COPY server.conf /etc/nginx/flowlink/server.conf
RUN sed -i 's/\r$//' /etc/nginx/conf.d/default.conf /etc/nginx/flowlink/server.conf \
    && mkdir -p /var/www/certbot \
    && nginx -t
