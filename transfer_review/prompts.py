"""Render one explicitly completed, host-reviewed prompt. No provider client."""
import re

from .checks.common import BASE, require


FIELDS = {
    'prior':{'task','access'},
    'fit':{'task','fit_inputs','access','training_limits','dev_contract'},
    'dev':{'dev_contract'},
    'freeze':{'artifact_contract'},
    'solve':{'task','interface','limits','access','deliverable','logging'},
}
PLACEHOLDER = re.compile(r'\{\{([a-z_]+)\}\}')


def templates():
    source=(BASE/'prompts.md').read_text(encoding='utf8')
    marker=chr(96)*3
    pairs=re.findall('^'+marker+r'([a-z]+)\n([\s\S]+?)\n'+marker+'$',source,re.M)
    require(len(pairs)==len(FIELDS) and set(dict(pairs))==set(FIELDS),'Unexpected prompt stages')
    for stage,template in pairs:
        names=PLACEHOLDER.findall(template)
        require(len(names)==len(FIELDS[stage]) and set(names)==FIELDS[stage],'Unexpected prompt fields')
    return dict(pairs)


def render(stage, fields):
    require(stage in FIELDS and type(fields) is dict and set(fields)==FIELDS[stage],
            'Supply exactly the approved fields for one stage')
    for value in fields.values():
        require(type(value) is str and value.strip() and PLACEHOLDER.search(value) is None,
                'Unfilled or recursive prompt placeholder')
    value = PLACEHOLDER.sub(lambda m: fields[m[1]],templates()[stage])
    return value.encode('utf8')
