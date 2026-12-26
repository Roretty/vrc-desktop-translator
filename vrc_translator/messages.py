from .backends import language_code

def format_translations(translations):
    return ' / '.join((language_code(target).upper()+': ' if len(translations)>1 else '')+text
                      for target,text in translations)
