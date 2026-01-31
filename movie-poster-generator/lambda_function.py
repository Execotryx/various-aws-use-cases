import boto3
import json
from openai import OpenAI
import base64
from typing import Any
from datetime import datetime
from os import environ
import logging
import re
from botocore.exceptions import ClientError

logger: logging.Logger = logging.getLogger()
logger.setLevel(logging.INFO)

REGION_NAME: str = 'eu-north-1'

class MoviePosterS3Client:
    __s3_client: Any
    __BUCKET_NAME: str
    
    def __init__(self) -> None:
        self.__s3_client = boto3.client('s3', region_name=REGION_NAME)
        self.__BUCKET_NAME = environ.get('BUCKET_NAME', 'bedrock-movie-posters-bucket')

    @property
    def _s3_client(self) -> Any:
        return self.__s3_client

    def save_poster_image(self, base64_image: str, file_name: str) -> str:
        # create a key to store the image in S3. The key should be year/month/day/filename.png
        try:
            now: datetime = datetime.today()
            image_storage_key: str = f"{now.year}/{now.month:02d}/{now.day:02d}/{file_name}"
            
            image_data: bytes = base64.b64decode(base64_image)
            self._s3_client.put_object(
                Bucket=self.__BUCKET_NAME,
                Key=image_storage_key,
                Body=image_data,
                ContentType='image/png'
            )
            
            s3_url: str = f"https://{self.__BUCKET_NAME}.s3.{REGION_NAME}.amazonaws.com/{image_storage_key}"
            logger.info(f"Poster saved to S3: {s3_url}")
            return s3_url
        except ClientError as e:
            logger.error(f"Failed to save poster to S3: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Error in save_poster_image: {str(e)}")
            raise

class MoviePosterImageGenerator:
    __ELABORATION_MODEL_ID: str = 'deepseek.v3-v1:0'
    __bedrock_client: Any
    __openai_client: OpenAI

    @property
    def _bedrock_client(self) -> Any:
        return self.__bedrock_client

    @property
    def _openai_client(self) -> OpenAI:
        return self.__openai_client

    def __init__(self) -> None:
        self.__bedrock_client = boto3.client('bedrock-runtime', region_name=REGION_NAME)
        self.__openai_client = OpenAI(api_key=environ['OPENAI_API_KEY'])

    def _elaborate_prompt(self, prompt: str) -> str:
        try:
            elaboration_prompt: str = (
                f"Elaborate the following image description to make it more detailed "
                f"and visually descriptive to generate a movie poster from it:\n###\n{prompt}\n###\n"
                "Respond only with the elaborated description."
                f"Elaborated Description:"
            )
            messages: list[dict[str, Any]] = [{'role': 'user', 'content': [{"text": elaboration_prompt}]}]
            response: dict[str, Any] = self._bedrock_client.converse(
                modelId=self.__ELABORATION_MODEL_ID,
                inferenceConfig={
                    'maxTokens': 640,
                    'temperature': 0.5
                },
                messages=messages)
            
            elaborated_text: str = response["output"]["message"]["content"][0]["text"].strip()
            logger.info("Prompt elaboration successful")
            return elaborated_text
        except ClientError as e:
            logger.error(f"Bedrock API error in _elaborate_prompt: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Error in _elaborate_prompt: {str(e)}")
            raise

    def _create_poster_name_from_description(self, description: str) -> str:
        try:
            poster_name_description_prompt: str = (
                f"Create a short and catchy movie poster name based on the following description:\n###\n{description}\n###\n"
                "Respond only with the movie poster name."
            )
            messages: list[dict[str, Any]] = [{'role': 'user', 'content': [{"text": poster_name_description_prompt}]}]
            response: dict[str, Any] = self._bedrock_client.converse(
                modelId=self.__ELABORATION_MODEL_ID,
                inferenceConfig={
                    'maxTokens': 60,
                    'temperature': 0.5
                },
                messages=messages)
            poster_name: str = response["output"]["message"]["content"][0]["text"].strip().replace(" ", "-").lower()
            # Sanitize poster name for filesystem safety
            poster_name = re.sub(r'[^a-z0-9-]', '', poster_name)
            logger.info(f"Generated poster name: {poster_name}")
            return poster_name
        except ClientError as e:
            logger.error(f"Bedrock API error in _create_poster_name_from_description: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Error in _create_poster_name_from_description: {str(e)}")
            raise

    def _generate_image(self, prompt: str) -> str:
        try:
            result: Any = self._openai_client.images.generate(
                model="gpt-image-1",
                prompt=prompt
            )
            image_base64: str = result.data[0].b64_json
            logger.info("Image generation successful")
            return image_base64
        except Exception as e:
            logger.error(f"OpenAI API error in _generate_image: {str(e)}")
            raise 
    
    def create_poster(self, prompt: str) -> dict[str, Any]:
        elaborated_prompt: str = self._elaborate_prompt(prompt)
        poster_name: str = self._create_poster_name_from_description(elaborated_prompt)
        base64_image: str = self._generate_image(elaborated_prompt)
        return {"poster_name": poster_name, "base64_image": base64_image}


movie_posters_s3: MoviePosterS3Client = MoviePosterS3Client()
movie_posters_bedrock: MoviePosterImageGenerator = MoviePosterImageGenerator()

def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    try:
        logger.info(f"Received event: {json.dumps(event)}")
        
        input_prompt: str = event.get('prompt', '')

        # Input validation
        if not input_prompt:
            logger.warning("Prompt not found in event")
            return {
                'statusCode': 400,
                'body': json.dumps({'error': 'Prompt not found'})
            }
        
        if len(input_prompt) > 5000:
            logger.warning(f"Prompt too long: {len(input_prompt)} characters")
            return {
                'statusCode': 400,
                'body': json.dumps({'error': 'Prompt exceeds maximum length of 5000 characters'})
            }
        
        # Sanitize input
        input_prompt = input_prompt.strip()
        
        logger.info("Creating movie poster...")
        poster_data: dict[str, Any] = movie_posters_bedrock.create_poster(input_prompt)
        s3_url: str = movie_posters_s3.save_poster_image(poster_data["base64_image"], f'{poster_data["poster_name"]}.png')

        logger.info("Movie poster created successfully")
        return {
            'statusCode': 200,
            'body': json.dumps({
                'message': 'Movie poster created successfully',
                'poster_name': poster_data["poster_name"],
                's3_url': s3_url
            })
        }
    except ClientError as e:
        logger.error(f"AWS service error: {str(e)}")
        return {
            'statusCode': 500,
            'body': json.dumps({'error': 'Failed to create movie poster due to AWS service error'})
        }
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        return {
            'statusCode': 500,
            'body': json.dumps({'error': 'Failed to create movie poster'})
        }