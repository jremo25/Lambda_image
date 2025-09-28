import boto3
import uuid
import traceback
import os
from PIL import Image, ImageOps

THUMBNAIL_SIZE = (250, 250)
DESTINATION_BUCKET = os.environ.get("DESTINATION_BUCKET")  # set by setup script

def image_resize(image_source_path, resized_cover_path):
    """Resize to a 250x250 cover (center-crop) using Pillow only."""
    with Image.open(image_source_path) as img:
        img = ImageOps.exif_transpose(img)
        cover = ImageOps.fit(img, THUMBNAIL_SIZE, Image.LANCZOS)
        save_kwargs = {}
        if (img.format or "").upper() in ("JPEG", "JPG"):
            save_kwargs.update({"optimize": True, "quality": 85})
        cover.save(resized_cover_path, img.format, **save_kwargs)

def handler(event, context):
    s3 = boto3.client('s3')
    try:
        for record in event.get('Records', []):
            bucket = record['s3']['bucket']['name']
            key = record['s3']['object']['key']

            # avoid loops if dest bucket ever triggers Lambda
            if key.lower().startswith("resized/"):
                print("Skip already-resized object:", key)
                continue

            ext = key.rsplit(".", 1)[-1].lower() if "." in key else ""
            if ext not in ("jpg", "jpeg", "png"):
                print("Skip non-image key:", key)
                continue

            item_uuid = uuid.uuid4()
            temp_dir = f"/tmp/{item_uuid}"
            os.makedirs(temp_dir, exist_ok=True)

            download_path = f"{temp_dir}/{os.path.basename(key)}"
            upload_path_thumbnail = f"/tmp/resized-{item_uuid}.{ext}"

            dest_bucket = DESTINATION_BUCKET
            dest_key = f"resized/{key}"

            print(f"Downloading s3://{bucket}/{key}")
            s3.download_file(bucket, key, download_path)

            print(f"Resizing to {THUMBNAIL_SIZE}")
            image_resize(download_path, upload_path_thumbnail)

            print(f"Uploading s3://{dest_bucket}/{dest_key}")
            content_type = "image/jpeg" if ext in ("jpg","jpeg") else "image/png"
            s3.upload_file(
                upload_path_thumbnail, dest_bucket, dest_key,
                ExtraArgs={"ContentType": content_type, "CacheControl": "max-age=31536000"}
            )

            # best-effort cleanup
            for p in (download_path, upload_path_thumbnail):
                try:
                    os.remove(p)
                except Exception:
                    pass
            try:
                os.rmdir(temp_dir)
            except Exception:
                pass

            print(f"Successfully resized {key}")

    except Exception as e:
        print(f"Error: {e}")
        print(traceback.format_exc())
        raise

    return {"statusCode": 200, "body": "Image resize completed successfully"}
