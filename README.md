# Panna

Ask questions about your PDFs in Hindi, English or Hinglish. Every result opens the exact page with the lines marked. If your PDFs do not cover it, Panna says so.

![Panna on a computer: a Hinglish question, the answer, and the page with the lines marked in yellow](docs/desktop.jpg)

It is made for places with long PDFs and many questions: a college prospectus, a hostel rule book, a shop policy, a product manual.

- **Three ways to ask.** A Hinglish question can find an English line, and an English question can find a Hindi one.
- **Every answer has its page.** Click a source and the page opens with the lines marked.
- **It can say no.** When nothing in the PDFs fits, it is built to say "Not found" instead of guessing.
- **It works without an AI key.** Search runs on your own computer, with no graphics card. A key adds short written answers.
- **Separate accounts.** Each user sees only their own PDFs and questions.

| On a phone | The page behind an answer |
|---|---|
| <img src="docs/phone-answers.jpg" alt="Answers in Hinglish and Hindi on a phone" width="300"> | <img src="docs/phone-page.jpg" alt="A Hindi page on a phone with the lines marked" width="300"> |

The college in these pictures is made up. The written answers come from Google Gemini.

## Start

You need [Python](https://www.python.org/downloads/) 3.11 or newer and [Git](https://git-scm.com/downloads).

    git clone https://github.com/kaz004/panna.git
    cd panna
    python run.py

Your browser opens http://localhost:8800. Create an account, add a PDF and ask. The first start takes a few minutes, because it installs what it needs and downloads the search models (about 240 MB).

What you can see after a question:

- **A match:** the lines are marked in yellow. Click them to open the page.
- **No clear answer:** the nearest lines are shown without yellow. They may not answer the question.
- **Not found:** nothing in your PDFs fits. "Show the nearest lines" lets you check this yourself.

## Written answers (optional)

Without an AI key, Panna shows the matching lines and their page. To also get a short written answer:

1. Copy `.env.example` to `.env`.
2. Paste your own key after `LLM_API_KEY=`. DeepSeek is set by default. For Google Gemini, run `python set_key.py` instead: it asks for the key and fills in the file.
3. Restart Panna.

With a key, the matching text from your PDFs is sent to that AI service. Never share the `.env` file.

## Limits

- Scanned pages and old Hindi fonts (such as Kruti Dev) are not searched. Panna warns you which pages. If Tesseract is installed, it tries to read them. Hindi PDFs made with "Microsoft Print to PDF" are repaired and can be searched.
- The first match is not always the right one. Read the marked lines before you rely on them.
- Without an AI key, a question in very different words can be missed. "What if I lose the bill?" does not find "unable to show the original invoice" as a match. Use the words the PDF would use, or open the nearest lines.

How exact is it? Real PDFs were tested with new questions in Hindi, English and Hinglish, without an AI key:

| | Right lines first | In the first three | No answer in the PDF: refused |
|---|---|---|---|
| New questions, first try | 96 of 135 | 111 of 135 | 44 of 48 |
| All test questions, after improving the search on them | 177 of 198 | 189 of 198 | 93 of 97 |

Expect something close to the first row on your own PDFs. "Refused" means that no line was shown as a match.

If your PDFs use a word that Panna does not connect with yours, add a line to `app/words.txt` (`English | Hindi | typed Hindi`) and restart.

## Tests

    python -m pip install pytest
    python tests/make_pdfs.py
    python -m pytest tests

Use the Python that `run.py` installed into (it prints the folder on the first start). `make_pdfs.py` builds the sample PDFs and needs Chrome or Edge.

## Online

The `Dockerfile` is meant for Google Cloud Run. Files saved on Cloud Run disappear when it restarts, so accounts and PDFs would be lost. To keep them, use a small server with a disk. Set `PANNA_SIGNUP_CODE` before others can reach the site.

## How it works

1. `app/pdfs.py` reads each page, repairs damaged Hindi text where it can, and warns about pages it cannot read.
2. `app/language.py` turns the question into English and Hindi wordings.
3. `app/search.py` looks for them by meaning and by words, then a small model scores the best lines.
4. `app/answer.py` shows those lines, or sends them to the AI service to write a short answer with sources.

Built with FastAPI, SQLite, pypdfium2 and plain JavaScript.

## License

[MIT](LICENSE), by Kavyansh Singh. The font is Anek Devanagari ([OFL](static/fonts/OFL.txt)). The search models are multilingual-e5-small (MIT) and mmarco-mMiniLMv2 (Apache 2.0). They are downloaded on the first start and are not part of this repository.
