import re
import urllib.request

url = "https://raw.githubusercontent.com/FortAwesome/Font-Awesome/master/svgs/solid/brain.svg"
try:
    with urllib.request.urlopen(url) as response:
        svg = response.read().decode('utf-8')
        path_match = re.search(r'd="([^"]+)"', svg)
        if path_match:
            print(path_match.group(1))
except Exception as e:
    print("Error:", e)
