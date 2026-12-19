"""Start the Tierline server:  python -m tierline  (then open http://localhost:8000)"""

import os

import uvicorn


def main() -> None:
    host = os.getenv("TIERLINE_HOST", "127.0.0.1")
    port = int(os.getenv("TIERLINE_PORT", "8000"))
    print(f"Tierline running at http://{host}:{port}")
    uvicorn.run("tierline.api:app", host=host, port=port)


if __name__ == "__main__":
    main()
