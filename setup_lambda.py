import boto3
import json
import time
import zipfile
import os
import random
import string
import subprocess
import shutil
from datetime import datetime
from botocore.exceptions import ClientError


class LambdaImageResizer:
    def __init__(self):
        self.iam_client = boto3.client('iam')
        self.lambda_client = boto3.client('lambda')
        self.s3_client = boto3.client('s3')
        self.sts_client = boto3.client('sts')

        # Generate very unique bucket names
        random_suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')

        # Create guaranteed unique bucket names
        self.source_bucket = f'img-resize-src-{random_suffix}-{timestamp}'
        self.dest_bucket = f'img-resize-dst-{random_suffix}-{timestamp}'

        print("Generated unique bucket names:")
        print(f"  Source: {self.source_bucket}")
        print(f"  Dest:   {self.dest_bucket}")

    def create_iam_role(self, role_name=None):
        """Create IAM role for Lambda with S3 access (kept simple)."""

        # Generate unique role name
        if not role_name:
            random_suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=6))
            role_name = f'lambda_s3_access_{random_suffix}'

        # Trust policy for Lambda
        trust_policy = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": "lambda.amazonaws.com"},
                    "Action": "sts:AssumeRole"
                }
            ]
        }

        try:
            response = self.iam_client.create_role(
                RoleName=role_name,
                AssumeRolePolicyDocument=json.dumps(trust_policy),
                Description='Allows Lambda functions to call AWS services on your behalf'
            )
            print(f"Created IAM role: {role_name}")

            # Attach policies (basic exec + S3 full for simplicity)
            policies = [
                'arn:aws:iam::aws:policy/AmazonS3FullAccess',
                'arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole'
            ]
            for policy_arn in policies:
                self.iam_client.attach_role_policy(RoleName=role_name, PolicyArn=policy_arn)

            print(f"Attached policies to role {role_name}")

            # Wait for role propagation
            time.sleep(10)

            self.role_name = role_name
            return response['Role']['Arn']

        except ClientError as e:
            if e.response['Error']['Code'] == 'EntityAlreadyExists':
                print(f"Role {role_name} already exists, getting ARN...")
                response = self.iam_client.get_role(RoleName=role_name)
                self.role_name = role_name
                return response['Role']['Arn']
            else:
                raise

    def create_s3_buckets(self):
        """Create S3 buckets."""
        region = boto3.session.Session().region_name

        for bucket_name in [self.source_bucket, self.dest_bucket]:
            try:
                # us-east-1 special case: no LocationConstraint
                if region == 'us-east-1':
                    self.s3_client.create_bucket(Bucket=bucket_name)
                else:
                    self.s3_client.create_bucket(
                        Bucket=bucket_name,
                        CreateBucketConfiguration={'LocationConstraint': region}
                    )
                print(f"✓ Created bucket: {bucket_name}")

            except ClientError as e:
                if e.response['Error']['Code'] == 'BucketAlreadyOwnedByYou':
                    print(f"Bucket {bucket_name} already owned by you, using it...")
                else:
                    raise

    def create_deployment_package(self):
        """Create deployment package (Pillow-only, built in Amazon Linux 2 via Docker)."""
        print("\nCreating deployment package...")

        package_dir = 'lambda_package'
        if os.path.exists(package_dir):
            shutil.rmtree(package_dir)
        os.makedirs(package_dir)

        # Write the handler (uses env var for DESTINATION_BUCKET)
        lambda_code = '''import boto3
import uuid
import traceback
import os
from PIL import Image, ImageOps

THUMBNAIL_SIZE = (250, 250)
DESTINATION_BUCKET = os.environ.get("DESTINATION_BUCKET")

def image_resize(src, dst):
    with Image.open(src) as img:
        img = ImageOps.exif_transpose(img)  # fix orientation from EXIF
        cover = ImageOps.fit(img, THUMBNAIL_SIZE, Image.LANCZOS)  # exact 250x250
        # keep format; optimize a bit for JPEG
        save_kwargs = {}
        if (img.format or "").upper() in ("JPEG", "JPG"):
            save_kwargs.update({"optimize": True, "quality": 85})
        cover.save(dst, img.format, **save_kwargs)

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

            tmp_id = uuid.uuid4()
            tmp_dir = f"/tmp/{tmp_id}"
            os.makedirs(tmp_dir, exist_ok=True)

            download_path = f"{tmp_dir}/{os.path.basename(key)}"
            upload_path = f"/tmp/resized-{tmp_id}.{ext}"
            dest_key = f"resized/{key}"

            print(f"Downloading s3://{bucket}/{key}")
            s3.download_file(bucket, key, download_path)

            print(f"Resizing to {THUMBNAIL_SIZE}")
            image_resize(download_path, upload_path)

            print(f"Uploading s3://{DESTINATION_BUCKET}/{dest_key}")
            content_type = "image/jpeg" if ext in ("jpg","jpeg") else "image/png"
            s3.upload_file(
                upload_path, DESTINATION_BUCKET, dest_key,
                ExtraArgs={"ContentType": content_type, "CacheControl": "max-age=31536000"}
            )

            # clean up
            for p in (download_path, upload_path):
                try: os.remove(p)
                except: pass
            try: os.rmdir(tmp_dir)
            except: pass

            print(f"OK {key} -> {dest_key}")

    except Exception as e:
        print("Error:", e)
        print(traceback.format_exc())
        raise

    return {"statusCode": 200, "body": "done"}
'''
        with open(os.path.join(package_dir, 'lambda_function.py'), 'w') as f:
            f.write(lambda_code)

        # Build ONLY Pillow in AL2 via Docker (Python 3.12)
        mount = os.path.abspath(os.getcwd()).replace("\\", "/")
        cmd = [
            "docker", "run", "--rm", "-v", f"{mount}:/var/task",
            "public.ecr.aws/sam/build-python3.12",
            "/bin/bash", "-lc",
            "python3 -m pip install --no-cache-dir pillow -t /var/task/lambda_package"
        ]
        print("Installing Pillow in Docker (Amazon Linux 2, Python 3.12)...")
        try:
            subprocess.run(cmd, check=True)
        except FileNotFoundError:
            raise RuntimeError(
                "Docker not found. Install Docker Desktop or build a Pillow Lambda Layer in CloudShell."
            )

        # Zip the package
        zip_file = 'lambda_function.zip'
        with zipfile.ZipFile(zip_file, 'w', zipfile.ZIP_DEFLATED) as z:
            for root, _, files in os.walk(package_dir):
                for file in files:
                    fp = os.path.join(root, file)
                    arc = os.path.relpath(fp, package_dir)
                    z.write(fp, arc)

        print(f"✓ Created deployment package: {zip_file}")
        return zip_file

    def create_lambda_function(self, function_name, role_arn, zip_file):
        """Create or update Lambda function."""
        with open(zip_file, 'rb') as f:
            zip_content = f.read()

        try:
            response = self.lambda_client.create_function(
                FunctionName=function_name,
                Runtime='python3.12',
                Role=role_arn,
                Handler='lambda_function.handler',
                Code={'ZipFile': zip_content},
                Description='Resizes images uploaded to S3',
                Timeout=60,
                MemorySize=512,
                Environment={'Variables': {'DESTINATION_BUCKET': self.dest_bucket}},
                Architectures=['x86_64']
            )
            print(f"✓ Created Lambda function: {function_name}")
            return response['FunctionArn']

        except ClientError as e:
            if e.response['Error']['Code'] == 'ResourceConflictException':
                print(f"Function {function_name} exists, updating code...")
                response = self.lambda_client.update_function_code(
                    FunctionName=function_name,
                    ZipFile=zip_content
                )
                # ensure env is set
                time.sleep(2)
                self.lambda_client.update_function_configuration(
                    FunctionName=function_name,
                    Runtime='python3.12',
                    Environment={'Variables': {'DESTINATION_BUCKET': self.dest_bucket}}
                )
                return response['FunctionArn']
            else:
                raise

    def add_s3_trigger(self, function_name):
        """Add S3 trigger to Lambda function (all ObjectCreated events)."""

        fn_cfg = self.lambda_client.get_function(FunctionName=function_name)['Configuration']
        function_arn = fn_cfg['FunctionArn']
        account_id = self.sts_client.get_caller_identity()['Account']

        statement_id = f's3-trigger-{self.source_bucket}'.replace('.', '-')[:63]
        try:
            self.lambda_client.add_permission(
                FunctionName=function_name,
                StatementId=statement_id,
                Action='lambda:InvokeFunction',
                Principal='s3.amazonaws.com',
                SourceArn=f'arn:aws:s3:::{self.source_bucket}',
                SourceAccount=account_id
            )
            print("✓ Added S3 invoke permission to Lambda")
        except ClientError as e:
            if e.response['Error']['Code'] == 'ResourceConflictException':
                print("S3 permission already exists")
            else:
                raise

        # Give permission a moment to propagate
        time.sleep(5)

        # Trigger on any object created; handler filters keys safely
        notification_configuration = {
            'LambdaFunctionConfigurations': [
                {'LambdaFunctionArn': function_arn, 'Events': ['s3:ObjectCreated:*']}
            ]
        }
        self.s3_client.put_bucket_notification_configuration(
            Bucket=self.source_bucket,
            NotificationConfiguration=notification_configuration
        )
        print(f"✓ Added S3 trigger from bucket {self.source_bucket}")

    def setup_complete_infrastructure(self):
        """Set up the complete infrastructure."""
        # Generate unique function name
        random_suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=6))
        function_name = f'ResizeImages_{random_suffix}'

        print("\n Starting Lambda image resizer setup...")
        print("Using unique names to avoid conflicts\n")

        # Create IAM role
        role_arn = self.create_iam_role()

        # Create S3 buckets
        self.create_s3_buckets()

        # Create deployment package
        zip_file = self.create_deployment_package()

        # Create Lambda function
        function_arn = self.create_lambda_function(function_name, role_arn, zip_file)

        # Add S3 trigger
        self.add_s3_trigger(function_name)

        print("\n✅ Setup complete!")
        print("\n Instructions:")
        print(f"1. Upload any image (jpg/jpeg/png) to: {self.source_bucket}")
        print(f"2. Resized images will appear in:     {self.dest_bucket}/resized/")
        print("\n Tip: Run 'python test_lambda.py' to test the setup")

        # Save configuration for other scripts
        config = {
            'function_name': function_name,
            'function_arn': function_arn,
            'source_bucket': self.source_bucket,
            'dest_bucket': self.dest_bucket,
            'role_name': self.role_name
        }
        with open('lambda_config.json', 'w') as f:
            json.dump(config, f, indent=2)

        return config


# Main execution
if __name__ == "__main__":
    setup = LambdaImageResizer()
    result = setup.setup_complete_infrastructure()


