"""Create AWS resources for the movie poster pipeline."""

import boto3
from botocore.exceptions import ClientError
from typing import TYPE_CHECKING
from abc import ABC, abstractmethod
from dotenv import load_dotenv
import argparse
import json
import io
import zipfile
if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import CreateBucketOutputTypeDef, HeadBucketOutputTypeDef
    from mypy_boto3_lambda.type_defs import FunctionConfigurationResponseTypeDef
    from mypy_boto3_iam import IAMClient
    from mypy_boto3_iam.type_defs import CreateRoleResponseTypeDef

class AwsResourceCreator(ABC):
    """Abstract base class for AWS resource creators."""

    @abstractmethod
    def create(self, region: str, arn: str = "") -> str | None:
        """Create the resource and return its ARN if created."""
        pass

class MoviePosterS3Creator(AwsResourceCreator):
    """Creates and manages the S3 bucket for movie posters."""
    __S3_BUCKET_NAME = "bedrock-movie-posters-bucket"

    @property
    def _s3_bucket(self) -> "S3Client":
        """Return the underlying S3 client."""
        return self.__s3_client

    @property
    def _region(self) -> str:
        """Return the AWS region used by this creator."""
        return self.__region

    def __init__(self, region: str = "eu-north-1"):
        """Initialize the S3 creator with a region."""
        load_dotenv()
        self.__s3_client: S3Client = boto3.client("s3", region_name=region)
        self.__region: str = region
        
    def create(self, region: str, arn: str = "") -> str | None:
        """Create the S3 bucket if it does not exist and return its ARN."""

        try:
            existing_bucket_data: HeadBucketOutputTypeDef = self.__s3_client.head_bucket(Bucket=self.__S3_BUCKET_NAME)
            return existing_bucket_data.get("BucketArn", "")
        except ClientError as client_error:
            error_code = client_error.response.get("Error", {}).get("Code")
            if error_code == "404":
                created_bucket_data: CreateBucketOutputTypeDef = self.__s3_client.create_bucket(
                    Bucket=self.__S3_BUCKET_NAME,
                    CreateBucketConfiguration={"LocationConstraint": region},
                )
                return str(created_bucket_data.get("BucketArn", ""))
            else:
                raise

class MoviePosterLambdaCreator(AwsResourceCreator):
    """Creates and manages the Lambda function for movie poster generation."""

    @property
    def _region(self) -> str:
        """Return the AWS region used by this creator."""
        return self.__region

    @property
    def _lambda_client(self):
        """Return the underlying Lambda client."""
        return self.__lambda_client
    
    def __init__(self, region: str = "eu-north-1"):
        """Initialize the Lambda creator with a region."""
        load_dotenv()
        self.__region: str = region
        self.__lambda_client = boto3.client("lambda", region_name=region)

    def _create_iam_role(self, account_id: str, bucket_arn: str) -> str:
        iam_client: "IAMClient" = boto3.client("iam")
        role_name: str = "lambda-execution-role"
        assume_role_policy_document: str = json.dumps({
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": "lambda.amazonaws.com"},
                    "Action": "sts:AssumeRole",
                },
            ],
        })

        permissions_policy_document: str = json.dumps({
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": [
                        "logs:CreateLogGroup",
                        "logs:CreateLogStream",
                        "logs:PutLogEvents",
                    ],
                    "Resource": "arn:aws:logs:*:*:*",
                },
                {
                    "Effect": "Allow",
                    "Action": ["s3:PutObject"],
                    "Resource": f"{bucket_arn}/*",
                },
                {
                    "Effect": "Allow",
                    "Action": ["bedrock:InvokeModel"],
                    "Resource": f"arn:aws:bedrock:*:{account_id}:model/*",
                },
            ],
        })

        print(assume_role_policy_document)

        try:
            role_data: CreateRoleResponseTypeDef = iam_client.create_role(
                RoleName=role_name,
                AssumeRolePolicyDocument=assume_role_policy_document,
                Description="IAM role for Lambda to generate movie posters and interact with S3 and Bedrock.")
            iam_client.put_role_policy(
                RoleName=role_name,
                PolicyName="lambda-execution-inline-policy",
                PolicyDocument=permissions_policy_document,
            )
            return role_data["Role"]["Arn"]
        except ClientError as client_error:
            if client_error.response.get("Error", {}).get("Code") == "EntityAlreadyExists":
                role_data = iam_client.get_role(RoleName=role_name)
                iam_client.put_role_policy(
                    RoleName=role_name,
                    PolicyName="lambda-execution-inline-policy",
                    PolicyDocument=permissions_policy_document,
                )
                return role_data["Role"]["Arn"]
            else:
                raise

    # Placeholder for Lambda creation logic
    def create(self, region: str, arn: str = "", account_id: str = "") -> str | None:
        """Create the Lambda if it does not exist and return its ARN."""

        role_arn: str = self._create_iam_role(account_id, arn)
        
        
        try:
            self._lambda_client.get_function(FunctionName="create_movie_poster_function")
        except ClientError as client_error:
            error_code = client_error.response.get("Error", {}).get("Code")
            if error_code == "ResourceNotFoundException":
                zip_buffer = io.BytesIO()
                with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
                    zip_file.writestr(
                        "lambda_function.py",
                        "def lambda_handler(event, context):\n    return 'Hello from Lambda'\n",
                    )
                zip_buffer.seek(0)
                lambda_created: FunctionConfigurationResponseTypeDef = self._lambda_client.create_function(
                    FunctionName="create_movie_poster_function",
                    Runtime="python3.13",
                    Role=role_arn,
                    Handler="lambda_function.lambda_handler",
                    Code={
                        "ZipFile": zip_buffer.read()
                    })
                return lambda_created.get("FunctionArn", "")
            else:
                raise

class CommandLineArgs:
    """Encapsulates command-line arguments for this script."""

    def __init__(self, account_id: str, region: str) -> None:
        """Create a command-line argument container."""
        self.__account_id: str = account_id
        self.__region: str = region

    @property
    def account_id(self) -> str:
        """Return the AWS account ID."""
        return self.__account_id

    @property
    def region(self) -> str:
        """Return the AWS region."""
        return self.__region

    @classmethod
    def parse(cls) -> "CommandLineArgs":
        """Parse command-line arguments into a CommandLineArgs instance."""
        parser = argparse.ArgumentParser(description="Create S3 bucket and Lambda for movie posters")
        parser.add_argument("--account_id", required=True, help="AWS account ID")
        parser.add_argument("--region", required=True, help="AWS region")
        args = parser.parse_args()
        return cls(account_id=str(args.account_id), region=str(args.region))

if __name__ == "__main__":
    args = CommandLineArgs.parse()

    s3_creator = MoviePosterS3Creator(region=args.region)
    bucket_arn = s3_creator.create(region=args.region)
    
    if bucket_arn:
        lambda_creator = MoviePosterLambdaCreator(region=args.region)
        lambda_arn = lambda_creator.create(region=args.region, arn=bucket_arn, account_id=args.account_id)
        if lambda_arn:
            print(f"Created Lambda Function ARN: {lambda_arn}")
        else:
            print("Lambda Function already exists.")