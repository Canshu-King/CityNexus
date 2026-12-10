'''Speech-only helpers for the opt-in bilingual stage mode.'''
import re


def chinese_phrases(text):
    # Keep punctuation boundaries; only split long clauses, never an ASCII word.
    parts=[]
    for clause in re.findall(r"[^。！？；，,!?;\n]+[。！？；，,!?;]*",text):
        line=""
        for token in re.findall(r"[a-zA-Z0-9][a-zA-Z0-9.'-]*|.",clause.strip()):
            if line and len(line)+len(token)>24:
                parts.append(line.strip())
                line=""
            line+=token
        if line.strip():parts.append(line.strip())
    return parts


def english_phrases(text):
    parts=[]
    for sentence in re.split(r"(?<=[!?;])\s+|(?<=[a-zA-Z]{2}\.)\s+(?=[A-Z])|\n+",text.strip()):
        words=sentence.split()
        parts.extend(" ".join(words[i:i+12]) for i in range(0,len(words),12))
    return parts


def render_english(text, synth, too_long, valid):
    '''Make verified 8-second clips without playing partial output on synth failure.'''
    def render(phrase):
        if not valid():return
        try:
            data=synth(phrase)
            if not valid():return
            if not isinstance(data,bytes) or not data:
                raise RuntimeError("empty English speech")
            if len(data)>64000:
                raise too_long("English clip exceeds board budget")
            yield data
        except too_long:
            words=phrase.split()
            if len(words)<2:raise
            mid=len(words)//2
            yield from render(" ".join(words[:mid]))
            yield from render(" ".join(words[mid:]))
    return [clip for phrase in english_phrases(text) for clip in render(phrase)]
