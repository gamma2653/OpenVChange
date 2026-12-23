# What the Linux test jobs in ci.json run in: the Pythons, Poetry, and the libraries PyAudio and Qt need.
FROM python:3.12
RUN apt-get update && apt-get install -y --no-install-recommends \
      portaudio19-dev libegl1 libgl1 libopengl0 libxkbcommon0 libfontconfig1 libdbus-1-3 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv "poetry>=2,<3" && uv python install 3.10 3.12
