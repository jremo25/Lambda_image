import boto3
import time
import json
import io
import sys
from PIL import Image
from botocore.exceptions import ClientError

def load_cfg(path="lambda_config.json"):
    with open(path, "r") as f:
        return json.load(f)

def create_test_image_bytes(w=800, h=600, color="red"):
    img = Image.new("RGB", (w, h), color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)
    return buf.getvalue()

def fetch_latest_log_events(function_name, limit_streams=1, limit_events=50):
    """Best-effort: print latest CloudWatch log events for this function."""
    logs = boto3.client("logs")
    log_group = f"/aws/lambda/{function_name}"
    try:
        streams = logs.describe_log_streams(
            logGroupName=log_group,
            orderBy="LastEventTime",
            descending=True,
            limit=limit_streams
        )["logStreams"]
        if not streams:
            print("(No log streams yet)")
            return
        stream_name = streams[0]["logStreamName"]
        events = logs.get_log_events(
            logGroupName=log_group,
            logStreamName=stream_name,
            limit=limit_events,
            startFromHead=False
        )["events"]
        print("\n--- Last CloudWatch log events ---")
        for e in events[-limit_events:]:
            msg = e.get("message", "").rstrip()
            print(msg)
        print("--- End logs ---\n")
    except ClientError as e:
        print(f"(Could not fetch logs: {e})")

def test_image_resizer():
    """Test by uploading a JPEG and verifying the resized output exists and is 250x250."""
    cfg = load_cfg()
    source_bucket = cfg["source_bucket"]
    dest_bucket = cfg["dest_bucket"]
    function_name = cfg.get("function_name")

    s3 = boto3.client("s3")

    print("Creating test image...")
    img_bytes = create_test_image_bytes(800, 600, "red")

    test_key = "test_image.jpg"
    print(f"Uploading {test_key} to s3://{source_bucket} ...")
    s3.put_object(
        Bucket=source_bucket,
        Key=test_key,
        Body=img_bytes,
        ContentType="image/jpeg"
    )

    resized_key = f"resized/{test_key}"
    print("Waiting for Lambda to process (polling for up to ~60s)...")

    found = False
    for _ in range(12):  # 12 * 5s = 60s
        try:
            s3.head_object(Bucket=dest_bucket, Key=resized_key)
            found = True
            break
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            if code in ("404", "NoSuchKey", "NotFound"):
                time.sleep(5)
            else:
                print(f"Unexpected error during head_object: {e}")
                time.sleep(5)

    if not found:
        print(f"❌ Resized image not found at s3://{dest_bucket}/{resized_key}")
        # Helpful diagnostics
        try:
            print("Listing destination prefix for clues:")
            resp = s3.list_objects_v2(Bucket=dest_bucket, Prefix="resized/")
            for obj in resp.get("Contents", []) or []:
                print(" -", obj["Key"])
        except ClientError as e:
            print(f"(Could not list dest bucket: {e})")

        if function_name:
            fetch_latest_log_events(function_name)
        sys.exit(1)

    print(f"✅ Found resized object: s3://{dest_bucket}/{resized_key}")
    # Download and verify dimensions
    obj = s3.get_object(Bucket=dest_bucket, Key=resized_key)
    resized_img = Image.open(io.BytesIO(obj["Body"].read()))
    print(f"Verified resized dimensions: {resized_img.size}")
    if tuple(resized_img.size) == (250, 250):
        print("✅ Size is 250x250 (thumbnail) — success!")
    else:
        print("Size is not 250x250. Check Lambda code/THUMBNAIL_SIZE and input aspect ratio.")

if __name__ == "__main__":
    test_image_resizer()
