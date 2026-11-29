# Live link on Oracle Always Free

The demo needs about 2 GB of memory with all models loaded (speech to text,
the Kokoro voice, bill OCR). Pick the server by what Oracle has free:

| Shape | Memory | What runs |
|---|---|---|
| Ampere A1.Flex, 2 OCPU / 12 GB (Always Free) | plenty | everything, as on the laptop |
| E2.1.Micro (Always Free) | 1 GB plus 2 GB swap | set `OC_TTS_ENGINE=piper`; replies are slower (a fraction of one CPU) |

## Steps
1. Create the VM in the home region (Ubuntu 22.04). Try A1.Flex first; on
   "out of capacity" use E2.1.Micro. Download the SSH key.
2. Open TCP 80 and 443 in the VCN security list and on the VM:
   `sudo iptables -I INPUT 6 -m state --state NEW -p tcp -m multiport --dports 80,443 -j ACCEPT && sudo netfilter-persistent save`
3. On a 1 GB VM add a 2 GB swapfile before building.
4. Install Docker (`curl -fsSL https://get.docker.com | sh`), copy the code
   (`git archive main | ssh ubuntu@IP 'mkdir -p opencounter && tar -x -C opencounter'`).
5. In `~/opencounter/.env` set `SITE_ADDRESS` (a DuckDNS name or
   `<ip-with-dashes>.sslip.io`) and, on a micro VM, `OC_TTS_ENGINE=piper`.
6. `docker compose -f docker-compose.yml -f deploy/oracle/docker-compose.oracle.yml up -d --build`
   The first build downloads the models (about 500 MB). Caddy gets an HTTPS
   certificate on its own.
7. Open `https://SITE_ADDRESS`, press Demo reset, run the Maggi sample.

## Public demo notes
- Anyone with the link can use the demo and press Demo reset; all data is
  synthetic. The mock Tally port is not exposed.
- The evening summary is off by default here.
- Keep it up until 2 Dec (hackathon rule), then stop it:
  `docker compose -f docker-compose.yml -f deploy/oracle/docker-compose.oracle.yml down`.
