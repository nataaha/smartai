# base image
FROM python:3.12

# -----------------------------------
# create required folder
RUN mkdir /app
RUN mkdir /app/smartai
RUN mkdir /opt/smartai

# -----------------------------------
# Copy required files from repo into image
COPY ./smartai/ /app/smartai
COPY ./package_info.json /app/
COPY ./bootstrap.sh /app/
COPY ./requirements.txt /app/
COPY ./setup.py /app/
COPY ./README.md /app/
COPY ./docker/config.conf /opt/smartai/config.ini
RUN touch /opt/smartai/cert_public.pem

# -----------------------------------
# switch to application directory
WORKDIR /app

# -----------------------------------
# update image os
RUN apt-get update && apt-get upgrade -y
RUN apt-get install -y libgl1 libpango-1.0-0 libpangoft2-1.0-0 && rm -rf /var/lib/apt/lists/*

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

ENTRYPOINT ["/bin/sh", "-c", "/app/bootstrap.sh"]
