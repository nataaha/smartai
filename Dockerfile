# base image
FROM python:3.12

# -----------------------------------
# create required folder
RUN mkdir /app
RUN mkdir /app/smartai

# -----------------------------------
# Copy required files from repo into image
COPY ./smartai/ /app/smartai
COPY ./package_info.json /app/
COPY ./bootstrap.sh /app/
COPY ./requirements.txt /app/
COPY ./setup.py /app/
COPY ./README.md /app/

# -----------------------------------
# switch to application directory
WORKDIR /app

# -----------------------------------
# update image os
RUN apt-get update && apt-get upgrade -y && && rm -rf /var/lib/apt/lists/*
RUN apt-get install ffmpeg libsm6 libxext6 -y

# -----------------------------------
# if you plan to use a GPU, you should install the 'tensorflow-gpu' package
# RUN pip install --trusted-host pypi.org --trusted-host pypi.python.org --trusted-host=files.pythonhosted.org tensorflow-gpu

# -----------------------------------
# environment variables
ENV PYTHONUNBUFFERED=1

# -----------------------------------
# run the app (re-configure port if necessary)
EXPOSE 5000
# CMD ["gunicorn", "--workers=1", "--timeout=3600", "--bind=0.0.0.0:5000", "smartai.app:create_app()"]

ENTRYPOINT ["pip install -r requirements.txt && pip cache purge && /app/bootstrap.sh"]