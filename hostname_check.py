import json
import socket
print(json.dumps({"hostname": socket.gethostname()}))
