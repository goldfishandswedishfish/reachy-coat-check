"""Minimal server to preview the settings page with correct styling."""
from starlette.applications import Starlette
from starlette.staticfiles import StaticFiles
from starlette.responses import FileResponse
from starlette.routing import Route, Mount
import uvicorn

async def homepage(request):
    return FileResponse("coat_check/static/index.html")

app = Starlette(routes=[
    Route("/", homepage),
    Mount("/static", StaticFiles(directory="coat_check/static"), name="static"),
])

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8042)
