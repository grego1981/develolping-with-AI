import asyncio
#from pprint import pprint
from googletrans import Translator

async def translate_text():
    async with Translator() as translator:
        result = await translator.translate('Δοκιμή μεταφρασης κειμένου')
#        print(type(result))
#        print("src:", result.src)
#        print("dest:", result.dest)
#        print("origin:", result.origin)
        print("text:", result.text)
#        print("pronunciation:", result.pronunciation)
#        print("extra_data:")
#        pprint(result.extra_data)   # the full dict, nicely formatted


asyncio.run(translate_text())