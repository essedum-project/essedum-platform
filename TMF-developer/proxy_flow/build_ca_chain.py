from pathlib import Path
inter = Path(r"d:\TMF\A2A-T\certs\infosys\intermediate\certs\intermediate.cert.pem").read_bytes()
root  = Path(r"d:\TMF\A2A-T\certs\infosys\root-ca\certs\ca.cert.pem").read_bytes()
Path(r"d:\TMF\proxy_flow\ca-chain.cert.pem").write_bytes(inter.rstrip() + b"\n" + root.rstrip() + b"\n")
