import os
from dotenv import load_dotenv
from virl2_client import ClientLibrary

load_dotenv()

cl = ClientLibrary(
    os.getenv("CML_WEB_URL"),
    os.getenv("CML_WEB_USER"),
    os.getenv("CML_WEB_PASSWORD"),
    ssl_verify=False,
)
lab = cl.join_existing_lab(os.getenv("CML_LAB_ID"))

for link in lab.links():
    iface_a, iface_b = link.interfaces
    print(f"{link.id}: {iface_a.node.label} ({iface_a.label}) <-> {iface_b.node.label} ({iface_b.label})")
