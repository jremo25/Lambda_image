import boto3, json
from botocore.exceptions import ClientError

def cleanup_resources():
    """Clean up resources from lambda_config.json"""
    with open('lambda_config.json') as f:
        cfg = json.load(f)

    lambda_client = boto3.client('lambda')
    iam = boto3.client('iam')
    s3 = boto3.client('s3')

    fn = cfg['function_name']
    role_name = cfg['role_name']
    buckets = [cfg['source_bucket'], cfg['dest_bucket']]

    # Delete Lambda function
    try:
        lambda_client.delete_function(FunctionName=fn)
        print(f"Deleted function: {fn}")
    except ClientError as e:
        print(f"Function delete: {e}")

    # Detach managed and inline policies, then delete role
    try:
        # detach managed
        for p in iam.list_attached_role_policies(RoleName=role_name)['AttachedPolicies']:
            iam.detach_role_policy(RoleName=role_name, PolicyArn=p['PolicyArn'])
        # delete inline
        for p in iam.list_role_policies(RoleName=role_name)['PolicyNames']:
            iam.delete_role_policy(RoleName=role_name, PolicyName=p)
        iam.delete_role(RoleName=role_name)
        print(f"Deleted role: {role_name}")
    except ClientError as e:
        print(f"Role delete: {e}")

    # Remove bucket notifications, then empty & delete buckets
    for b in buckets:
        try:
            s3.put_bucket_notification_configuration(Bucket=b, NotificationConfiguration={})
        except ClientError:
            pass
        try:
            # delete all versions if versioned
            try:
                vers = s3.list_object_versions(Bucket=b)
                for obj in vers.get('Versions', []) + vers.get('DeleteMarkers', []):
                    s3.delete_object(Bucket=b, Key=obj['Key'], VersionId=obj['VersionId'])
            except ClientError:
                pass
            # delete all objects (non-versioned)
            paginator = s3.get_paginator('list_objects_v2')
            for page in paginator.paginate(Bucket=b):
                for obj in page.get('Contents', []) or []:
                    s3.delete_object(Bucket=b, Key=obj['Key'])
            s3.delete_bucket(Bucket=b)
            print(f"Deleted bucket: {b}")
        except ClientError as e:
            print(f"Bucket delete {b}: {e}")

if __name__ == "__main__":
    ans = input("Delete all resources from lambda_config.json? (yes/no): ").strip().lower()
    if ans == "yes":
        cleanup_resources()
    else:
        print("Cancelled")
