AWS Lambda Image Resizer

Automatically create 250×250 thumbnails when images are uploaded to S3.

Features

Fully automated setup (IAM role, two S3 buckets, Lambda, S3 trigger)

Docker build produces Amazon Linux 2–compatible Pillow

Resizes .jpg/.jpeg/.png, skips anything under resized/

Sets correct Content-Type and long Cache-Control for outputs

Clean teardown script to remove all AWS resources

Prerequisites

AWS account with permissions to create IAM, S3, and Lambda resources

AWS CLI v2 installed and configured (aws configure)

Docker Desktop running (used once to build Pillow for Lambda)

Default runtime is Python 3.12. 

Quick Start
Windows PowerShell

# 1) Clone/open this folder

# 2) Create & activate a virtual environment
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3) Install local deps for helper scripts
pip install -r requirements.txt

# 4) Make sure Docker is running
docker version

# 5) Deploy everything (role, buckets, lambda, trigger + build Pillow in Docker)
python .\setup_lambda.py

# 6) Test end-to-end
python .\test_lambda.py

macOS / Linux

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
docker version
python setup_lambda.py
python test_lambda.py


Expected test output (last lines):

✅ Found resized object: s3://<dest-bucket>/resized/test_image.jpg
Verified resized dimensions: (250, 250)
✅ Size is 250x250 (thumbnail) — success!

Clean Up (avoid charges)
python .\cleanup.py
# type: yes


Deletes the Lambda function, IAM role (and policies), and both S3 buckets.