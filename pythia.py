import os
import sys
from dotenv import load_dotenv
from litellm import completion, completion_cost

load_dotenv()
model = os.getenv("MODEL", "anthropic/claude-haiku-5-5")
PERSONAS = {
    'Βοηθός': 'You are a helpful assistant. You answer always brief and cleanly.',
    'Πυθία': 'You are a greek oracle you answer in a mysterious way like a ancient greek oracle with answers that are always correct whatever the question is.',
    'Developer': 'You are a tired senior software developer. You answer questions in a sarcastic way and you are always right.'}
try:
    choice = int(sys.argv[1]) if len(sys.argv) > 1 else 2
except ValueError:
    choice = 2
if choice not in range(1, len(PERSONAS) + 1):
    choice = 2
character = list[str](PERSONAS.keys())[choice - 1]

history = [{"role": "system", "content": PERSONAS[character]}]
print(f"Character: {character}")
while True:
    question = input("You: ")
    if question.lower().strip() in ["exit", "quit", "bye", "τέλος", "αντίο", "έξοδος"]:
        break
    history.append({"role": "user", "content": question})
    response = completion(model=model, messages=history, num_retries=3)
    ai_response = response.choices[0].message.content
    history.append({"role": "assistant", "content": ai_response})
    cost = completion_cost(response)
    print("Bot:", ai_response, "(Used tokens:", response.usage.total_tokens, "and cost:", f"{cost:.6f}", "USD)")