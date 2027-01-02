import sys

with open("/tmp/rvd-api-assets.conf", "r") as f:
    config = f.read()

location_assets = """
    location /assets/ {
        alias /home/deploy/assets/;
        expires 1y;
        add_header Cache-Control "public, immutable";
        access_log off;
    }
"""

# Insert before static
new_config = config.replace("    location /static/ {", location_assets + "\n    location /static/ {")

with open("/tmp/rvd-api-assets-final.conf", "w") as f:
    f.write(new_config)
