FROM debian:trixie-slim

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       apache2 libapache2-mod-auth-mellon openssl ca-certificates \
    && a2enmod ssl headers proxy proxy_http auth_mellon \
    && a2dissite 000-default \
    && rm -rf /var/lib/apt/lists/*

COPY bootstrap.conf /etc/apache2/sites-available/writing-tutor-bootstrap.conf
COPY index.html /var/www/writing-tutor-bootstrap/index.html
RUN a2ensite writing-tutor-bootstrap

EXPOSE 80 443
CMD ["apache2ctl", "-D", "FOREGROUND"]
