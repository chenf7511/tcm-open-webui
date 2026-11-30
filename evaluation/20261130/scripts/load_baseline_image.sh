#!/bin/sh
set -eu
cd /root/chat-platform-evaluation-20261130
mkdir -p private/image-transport
gh run download 46370216674 -R chenf7511/tcm-librechat -n librechat-baseline-4700c44-amd64 -D private/image-transport
cd private/image-transport
sha256sum -c archive.sha256
docker load -i librechat-baseline.tar.gz
docker image inspect ghcr.io/librechat-ai/librechat-dev-api:4700c44eb77c142b4f9f8b87476924f22890eb39 --format '{{json .Config.Labels}}'
date -Is
