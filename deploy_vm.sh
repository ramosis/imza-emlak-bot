#!/usr/bin/env bash
set -euo pipefail

echo "==> 2 GB swap alani kontrol ediliyor (e2-micro 1 GB RAM icin)..."
if ! swapon --show | grep -q '/swapfile'; then
  sudo fallocate -l 2G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=2048
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  if ! grep -q '/swapfile' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
  fi
fi

echo "==> Docker ve Docker Compose kontrol ediliyor..."
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
fi

if ! docker compose version >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y docker-compose-plugin
fi

echo "==> Bot konteyneri olusturuluyor ve baslatiliyor..."
mkdir -p data assets
sudo docker compose up -d --build
sudo docker compose ps
echo "==> Tamamlandi! Loglari gormek icin: sudo docker compose logs -f"
