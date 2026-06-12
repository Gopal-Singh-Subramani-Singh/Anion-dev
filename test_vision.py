from ollamafreeapi import OllamaFreeAPI
from ollama import Client
import random

def test():
    api = OllamaFreeAPI()
    for model in ["llama3.2-vision:11b", "llava:latest"]:
        servers = api.get_model_servers(model)
        for server in servers:
            try:
                print(f"Trying {model} on {server['url']}")
                client = Client(host=server['url'])
                res = client.generate(model=model, prompt="Hello", options={"num_predict": 10})
                print("Success:", res['response'])
                return
            except Exception as e:
                print("Error:", e)

test()
