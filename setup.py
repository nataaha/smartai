import setuptools

with open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

with open("requirements.txt", "r", encoding="utf-8") as f:
    requirements = f.read().split("\n")

setuptools.setup(
    name="smartai",
    version="1.0.0",
    author="Alex Tumwesigye",
    author_email="atumwesigye@gmail.com",
    description="ALKIP Smart AI system",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/nataaha/smartai",
    #packages=setuptools.find_packages(),
    package_dir ={'':'smartai'},
    packages=setuptools.find_namespace_packages(where='smartai',exclude=['contrib', 'docs', 'tests']),
    classifiers=[
        "Programming Language :: Python :: 3",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
    ],
    python_requires=">=3.11.0",
    install_requires=requirements,
)