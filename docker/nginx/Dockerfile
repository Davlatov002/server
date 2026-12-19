# FlowLink uchun nginx: sozlama image ichida (hostdagi nginx'ga tegmaydi).
FROM nginx:stable-alpine
LABEL uz.flowlink.project="flowlink"
COPY flowlink.conf /etc/nginx/conf.d/default.conf
RUN sed -i 's/\r$//' /etc/nginx/conf.d/default.conf && nginx -t
