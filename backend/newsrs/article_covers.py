"""Render bounded static feed images for the local player."""
from io import BytesIO
from threading import BoundedSemaphore

from fastapi import HTTPException, Response
from PIL import Image, UnidentifiedImageError

from newsrs.rss_fetch import FetchError, fetch_feed

_slots = BoundedSemaphore(4)


def cover_response(url: str, small: bool):
    if not _slots.acquire(timeout=1):
        raise HTTPException(503, 'Obrázky se načítají.')
    try:
        payload = fetch_feed(url, image=True).body
        with Image.open(BytesIO(payload), formats=('JPEG', 'PNG', 'WEBP')) as image:
            if image.width * image.height > 12_000_000 or getattr(image, 'n_frames', 1) != 1:
                raise ValueError
            image.thumbnail((160, 160) if small else (1280, 960))
            output = BytesIO()
            image.convert('RGB').save(output, format='JPEG', quality=83)
        return Response(output.getvalue(), media_type='image/jpeg', headers={
            'Cache-Control': 'private, max-age=300', 'X-Content-Type-Options': 'nosniff'})
    except (FetchError, OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise HTTPException(404, 'Obrázek není dostupný.') from error
    finally:
        _slots.release()
