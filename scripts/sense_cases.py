"""Small original contrast set. Labels refer to the installed Oxford 9 bilingual index.
0 = no accurate entry for the specialized meaning, not a generic approximate match.
"""
import re
import oxford

TEXT = """game|3|You cannot invite a fifth member to your [party].
game|8|A single [spell] can turn the prince into a frog.
game|8|Sound the horn and lead the cavalry [charge] at dawn.
game|8|Remember to [save] your progress before you quit the game.
game|1|My [quest] for the lost crown took me beyond the mountains.
game|8|I loved playing the villain because he was a complex [character].
game|6|Stamp the royal [seal] on every order I sign.
game|4|The airship is [bound] for the ruins of the capital.
game|5|Stay perfectly [still] until the guard turns away.
game|26|Hurry, [light] the torches before the monsters arrive.
story|4|The child sat on the muddy [bank] of the river.
story|1|This [bank] offers a low interest rate on mortgages.
story|15|He paid a heavy [fine] for parking on the bridge.
story|1|She could not [bear] to watch him suffer.
story|13|The hungry [bear] sniffed at the door of our tent.
story|1|She placed a rose on her father's [grave].
story|3|Without an antidote, the boy is in [grave] danger.
story|4|They drank from a mountain [spring] above the village.
story|15|Her uncle left her the old cottage in his [will].
story|13|Even in prison he never lost the [will] to live.
study|4|Neither [party] may cancel the contract without notice.
study|2|The court reduced his prison [sentence] to three years.
study|5|Underline the grammatical [subject] of the following sentence.
study|4|Each [subject] in the clinical trial received a different dose.
study|10|The magnetic [field] was strongest near the pole.
study|11|Calculate the net [force] on the moving particle.
study|14|Raise the expression in brackets to the third [power].
study|3|The derivative of a constant [function] is zero.
study|3|The mathematician found a shorter [proof] of the theorem.
study|16|Add all five values and divide by five to obtain the [mean].
missing|0|Our [tank] needs to draw enemy attacks away from the healer.
missing|0|The final [boss] drops a rare weapon when defeated.
missing|0|In geometry, a [normal] to a surface is perpendicular to its tangent plane.
missing|0|In algebra, a [ring] has two operations, addition and multiplication.
missing|0|The knowing [subject] constitutes the object of experience.
missing|0|In this programming language, each [class] can inherit methods from its parent."""


def cases(db):
    rows=[]
    for line in TEXT.splitlines():
        group, gold, example=line.split('|')
        target=re.search(r'\[(\w+)\]',example)[1]
        senses=oxford.article(db,target,"oald9")["senses"]
        assert 0<=int(gold)<=len(senses)
        rows.append((target,example,int(gold),senses,group))
    return rows
