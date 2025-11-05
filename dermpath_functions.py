import pandas as pd
import re
import numpy as np
from thefuzz import fuzz
from thefuzz import process

import json
import requests
from datetime import datetime, timedelta, timezone
from requests.structures import CaseInsensitiveDict
import uuid
import base64
import json

from epic_lib.cloud import (
    SecretProvider,
    WebCallout
)

from epic_lib import (
    get_logger
)
#import jwt


def clean_part(text):
    ftext = text.lower().replace(' skin ', ' ').replace('shave','').replace('biopsy', '').replace('excision','')
    ftext = re.sub('-dermatopathology.*','',ftext)
    ftext = re.sub('\(.*\)','',ftext)
    ftext = re.sub('\".*\"','',ftext)
    ftext = re.sub(' [a-z][\.:]*$','', ftext)
    t0=ftext.lower().replace(',',' ').replace('/',' ').replace('\/',' ').replace('\\',' ').replace(':', ' ').replace('\(','').replace('\)','').replace('(','').replace(')','').strip()
    t0 = re.sub('^skin ',' ',t0)
    t0 = re.sub("\s\s+", " ", t0)
    return t0.strip()

def clean_note(text):
    t0 = re.sub('REVISED RESULTS.*','', text, re.IGNORECASE)
    t0 = re.sub('Clinical Information BCC','', t0, re.IGNORECASE)
    t0 = re.sub('\\\\[a-z0-9]+\s?',' ', t0.lower())
    t0 = re.sub('\{.*?\}',' ', t0)
    t0 = re.sub('\<.*?\>',' ', t0)
    t0 = re.sub('\{',' ', t0)
    t0 = re.sub('\}',' ', t0)
    t0 = re.sub('\(',' ', t0)
    t0 = re.sub('\)',' ', t0)
    t0 = re.sub('\&\#xd;',' ', t0)
    t0 = re.sub('c4d',' ', t0)
    t0=t0.replace(',',' ').replace('/',' ').replace('\/',' ').replace('\\',' ').replace(':', ' ').strip()
    t0 = re.sub("\s\s+", " ", t0)
    return t0.strip()

def part_from_note(text):
    #find parts that are listed in double quotes
    tlist=list(set(re.findall('".*?"',text)))
    #remove names
    ucase = [sum(map(str.isupper,a)) for a in tlist]
    if len(tlist)>0:
        t0 = tlist[ucase==min(ucase)][0]
    else:
        t0 = ''
    t0=t0.replace('"','').replace('(','').replace(')','')
    #if empty, find parts from final diagnosis
    if t0=='':
        if re.findall('skin[^\.].*shave biopsy|skin[^\.].*punch biopsy', text.lower()):
            t0 = re.findall('skin[^\.].*shave biopsy|skin[^\.].*punch biopsy', text.lower())[0]
    return t0.strip()

def find_best_part(text, choices):
    match = process.extract(text, choices, scorer=fuzz.token_set_ratio)
    best_score = match[0][1]
    if best_score>80:
        d=sorted([m[0] for m in match if m[1]==best_score])[-1]
    else:
        d=''
    return d

#update to include fuzzy matching of part name
def find_size(text, samples):
    try:
        sizes = []
        for m in re.finditer('[0-9]\.[0-9][\sx]+[0-9]\.[0-9][\sx]+[0-9]\.[0-9]|[0-9]\.[0-9][\sx][cm]m', text, re.IGNORECASE):
            sizes.append([m.start(),  m.group(0).strip()])

        parts = []
        for m in re.finditer(samples, text):
            parts.append([m.start(),  m.group(0)])

        x = ''
        for p in parts:
            for s in sizes:
                if p[0]<s[0]:
                    x=s[1]
                    break
        if x=='':
            if len(sizes)>0:
                x = sizes[0][1]
    except:
        x=''
    return x


def find_diagnosis(text):
    #add fuzzy substring matching
    d = ''
    if text.sample_size==1:
        a=None
        b = [text.final_diagnosis.upper().strip()]
    elif len(text.BLOCK_INSTANCE_NEXT)==0:
        a = re.findall(r'\b'+text.BLOCK_INSTANCE+'[\.\) ].*', text.final_diagnosis, re.IGNORECASE)
        b = re.findall(r'\b'+text.PART_DESCRIPTION+'.*', text.final_diagnosis, re.IGNORECASE)
    else:
        a = re.findall(r'\b'+text.BLOCK_INSTANCE+'[\.\) ].*?'+r'\b'+text.BLOCK_INSTANCE_NEXT+'[\.\) ]', text.final_diagnosis, re.IGNORECASE)
        b = re.findall(r'\b'+text.PART_DESCRIPTION+'.*?'+r'\b'+text.PART_DESCRIPTION_NEXT, text.final_diagnosis, re.IGNORECASE)
    if b:
        d = ' '.join(b)#b[0].lower().strip()
    elif a:
        d = ' '.join(a)#a[0].lower().strip()
    return d.lower()

def find_note_part(text):
    #add fuzzy substring matching
    d = ''
    if text.sample_size==1:
        a=None
        b = [text.note.lower().strip()]
    elif type(text.BLOCK_INSTANCE_NEXT)==float:
        a = re.findall(text.BLOCK_INSTANCE+'[\.\) ].*', text.note)
        b = re.findall(text.PART_DESCRIPTION+'.*', text.note)
    else:
        a = re.findall(text.BLOCK_INSTANCE+'[\.\) ].*?'+text.BLOCK_INSTANCE_NEXT+'[\.\) ]', text.note)
        b = re.findall(text.PART_DESCRIPTION+'.*?'+text.PART_DESCRIPTION_NEXT, text.note)
    if b:
        d = b[0].lower().strip()
    elif a:
        d = a[0].lower().strip()
    return d

def biop_type(text):
    if re.findall('shave biopsy|punch biopsy', text):
        return re.findall('shave biopsy|punch biopsy', text)[0]
    else:
        return ''

def section_count(text):
    subtext = re.findall('specimen is[\w\s]*submitted[\w\s]*in cassette[\w\s]*?\.', text.lower())
    #re.findall('[A-Z][0-9]', subtext)
    return len(subtext)
    #return subtext

def find_best_diagnosis_single(text, choices, diagnosis_type):
    d = ['','']
    best_score = 0
    if text!='':
        try:
            match = process.extract(text, choices, scorer=fuzz.token_set_ratio)
            best_score = match[0][1]
            #if best_score>80:
            d=sorted([(m[0],diagnosis_type[m[0]]) for m in match if m[1]==best_score],key = lambda x: (x[1].find('malignant'),x[1].find('melano'),len(x[0])))[-1]
            #if len(set([diagnosis_type[m[0]] for m in match if  m[1]==best_score and 'malignant' in diagnosis_type[m[0]]]))>1:
            #    d = (d[0], d[1] + ' and other malignant types')

        except:
            pass
    else:
        best_score = 0
        d = ['','']
    return [d[0],d[1], best_score]


def breslow_depth(text):
    x = ''
    if re.findall('(?<=breslow thickness)?[0-9\.\sx ]+mm|(?<=breslow depth)?[0-9\.\sx ]+mm', text):
        x=re.findall('(?<=breslow thickness)?[0-9\.\sx ]+mm|(?<=breslow depth)?[0-9\.\sx ]+mm', text)[0]
    try:
        x = float(x.replace('mm','').strip())
    except:
        x = np.nan
    return x

def clark_level(text):
    x = ''
    if re.findall('(?<=clark ).*?[.0-9a-z]+', text):
        x=' '.join(re.findall('(?<=clark ).*?[.0-9a-z]+', text))
    return x

def t_classification(text):
    x = ''
    if re.findall('(?<=t.classification).*?[.0-9a-z]+', text):
        x=' '.join(re.findall('(?<=t.classification).*?[.0-9a-z]+', text))
    return x

def severe_atypia(text):
    x = 0
    if re.findall('severe.*atypia', text):
        x=1
    return x

def reexcision(text):
    x = 0
    if re.findall('re-excision|reexcision|re-biopsy|rebiopsy|biopsy-proven|biopsy proven', text):
        if re.findall('complete surgical re-excision.*margins.*recommended|complete surgical re-excision.*margins.*indicated|re-excision.*recommended|recommend.*re-excision|complete surgical reexcision.*margins.*recommended|complete surgical reexcision.*margins.*indicated|reexcision.*recommended|recommend.*reexcision|consider re-biopsy|consider rebiopsy|re-excision.*advised|reexcision.*advised', text):
            x=0
        else:
            x=1
    return x


def fuzzy_substring(needle, hay):
    needle_length  = len(needle.split())
    max_sim_val    = 0
    max_sim_string = u""

    for ngram in ngrams(hay.split(), needle_length + int(.2*needle_length)):
        hay_ngram = u" ".join(ngram)
        similarity = SM(None, hay_ngram, needle).ratio() 
        if similarity > max_sim_val:
            max_sim_val = similarity
            max_sim_string = hay_ngram
            idx = str.find(hay,max_sim_string)
    return max_sim_val, max_sim_string, idx

def partial_lesion_flag(text):
    if text !='':
        size = len(text.split('x'))
    else:
        size=0
    if size>= 2:
        return 0
    else:
        return 1
    
def max_lesion_size(text):
    if text !='':
        size = 0
        for t in text.replace('x',' ').replace('cm','').strip().split(' '):
            try:
                if float(t)> size:
                    size = float(t)
            except:
                pass
        return size*1.2
    else:
        return np.nan#None



def find_history(text):
    t0 = text
    h = re.findall('(?<=DERMATOLOGIC HISTORY).*?skin cancer|(?<=MEDICAL HISTORY).*?skin cancer', t0, re.IGNORECASE)
    fm = re.findall('(?<=FAMILY HISTORY).*?skin cancer|(?<=FAMILY DERMATOLOGIC HISTORY).*?skin cancer', t0, re.IGNORECASE)
    if len(h)>=1:
        h = h[0].strip()
    else:
        h=''
    if len(fm)>=1:
        fm = fm[0].strip()
    else:
        fm=''
    return h,fm

def find_letter(text):
    #add fuzzy substring matching
    d = ''
    d2 = ''
    t0 = re.findall('send .+?letter|bcc.*?letter|scc.*?letter|ak.*?letter|benign.*?letter|b9.*?letter|already treated letter|excision.*letter', text.CLINICAL_DOCUMENT_TEXT.lower(), re.IGNORECASE)        
    
    if text.SAMPLE_COUNT==1:
        d =  text.CLINICAL_DOCUMENT_TEXT.lower()
    elif len(t0)==text.SAMPLE_COUNT:
        d = t0[text.PART_INSTANCE-1]
    elif 'x'+str(text.SAMPLE_COUNT) in text.CLINICAL_DOCUMENT_TEXT.lower():
        d =  ' '.join(re.findall('.*x'+str(text.SAMPLE_COUNT), text.CLINICAL_DOCUMENT_TEXT.lower()))
    
    elif type(text.BLOCK_INSTANCE_NEXT)==float:
        d =  ' '.join(re.findall(text.BLOCK_INSTANCE+'[\.\)\- ].*', text.CLINICAL_DOCUMENT_TEXT))
        d2= ' '.join(re.findall(text.PART_DESCRIPTION.lower()+'.*', text.CLINICAL_DOCUMENT_TEXT.lower()))
   
    elif type(text.BLOCK_INSTANCE_NEXT)==str:
        d =  ' '.join(re.findall(text.BLOCK_INSTANCE+'[\.\)\- ].*?'+text.BLOCK_INSTANCE_NEXT+'[\.\)\- ]', text.CLINICAL_DOCUMENT_TEXT))
        d2 =  ' '.join(re.findall(text.PART_DESCRIPTION.lower()+'.*?'+text.PART_DESCRIPTION_NEXT, text.CLINICAL_DOCUMENT_TEXT.lower()))  
    else:
        d = ''
    return (d+d2).lower()


def find_headers(text):
    return [i[0].strip() for i in re.finditer('[A-Z ;:]{4,30}?  ', text)]
    #return [(i[0].strip(), i.span()[0]) for i in re.finditer('[A-Z ;:]{4,30}?  ', text)]

def find_ulceration(text):
    x = '|'.join(re.findall('\W+(?:\w+\W+){0,3}?ulceration',text, re.IGNORECASE)).lower()+'|'.join(re.findall('ulceration:.*?:',text, re.IGNORECASE)).lower()
    negation = re.findall('no|without|none|w/o|not identified|absent|absence', x , re.IGNORECASE)
    if len(x)==0 or len(negation)>0:
        return 0
    else:
        return 1
    
def select_letter(text):
    letters = ''
    treatment = ''
    reason = ''
    if text['re_excision']==1:
        if text['margins_clear']==1:
            letters = 'Re-excision margins clear'
            treatment = 'out'
            reason = 'margins clear'
        else:
            letters = 'Re-excision'
            treatment = 're-excision'
            reason = 'margins not clear'
    elif 'frozen section' in text['note_part'] or 'frozen biopsy' in text['note_part']:
        letters = 'Frozen section specimen, no recommendation'
    elif text['diag']=='':
        letters = 'Diagnosis not parsed'
    elif text['best_diagnosis']=='':
        letters = 'Diagnosis not found'
    elif text['negative_diag']==1:
        letters = 'Negative diagnosis, needs review'
    elif text['best_diagnosis_score']<80:
        if text['comment_flag']:
            letters = 'See comment, needs review'
        elif text['diag_length']>300:
            letters = 'Descriptive, needs review'
        elif 'separate report' in text['diag']:
            letters = 'Separate report'
        else:
            letters = 'Poor diagnosis match'
    elif text['best_match']=='':
        letters = 'Part match not found'
    elif text['part_final']=='':
        letters = 'part not found'    
    elif 'malignant' not in text['type']:
        if ('nevus' in text['type']) and (text['severe_atypia']>0):
            if text['margins_clear']==1:
                letters='severely atypical nevus out'
                treatment = 'out'
                reason = 'margins clear'
            else:
                letters='severely atypical nevus needs excision'
                treatment = 'excision'
                reason = 'severely atypical nevus, margins not clear'
        elif ('nevus' in text['type']) and ('moderate' in text['diag']):
            if text['margins_clear']==1:
                letters='atypical nevus out'
                treatment = 'out'
                reason = 'moderately atypical nevus, margins clear'
            else:
                if text['max_lesion_size']>8:
                    letters='atypical nevus needs excision'
                    treatment = 'excision'
                    reason = 'moderately atypical nevus, margins not clear'
                else:
                    letters='nevus nothing needed'
                    treatment = 'out'
                    reason = 'nevus'
        elif 'ak' in text['type']:
            if text['margins_clear']==1:
                letters='ak out'
                treatment = 'out'
                reason = 'margins clear'
            else:   
                letters='ak letter'
                treatment = 'out'
                reason = 'margins not clear'
        elif 'inflammatory' in text['type']:
            letters='inflammatory, no recommendation'
            treatment = 'no recommendation'
            reason = 'inflammatory'
        else:
            letters='benign'
            treatment = 'out'
            reason = 'benign'
    elif 'malignant' in text['type']:
        if 'melanocytic' in text['type']:
            clark_level= text['clark_level']
            breslow_thickness = text['breslow_depth']
            ulceration = find_ulceration(text['diag'])
            if text['is_mohs']==1:
                letters='melanoma recommending mohs '+text['mohs_subtype']
                treatment = 'mohs'
                reason = text['mohs_reason']
            else:
                letters='melanoma recommending excision '
                treatment = 'excision'
                if 'in situ' in text['type']:
                    reason='melanoma in situ, Tis'
                elif np.isnan(breslow_thickness)==False:
                    if breslow_thickness<0.8:
                        if ulceration==0:
                            reason = 'melanoma, T1a'
                        else:
                            reason = 'melanoma, T1b'
                    elif breslow_thickness>=0.8 and breslow_thickness<=1.0 and ulceration==0:
                        reason = 'melanoma, T1b'
                    elif breslow_thickness>1 and breslow_thickness<=2:
                        if ulceration==0:
                            reason = 'melanoma, T2a'
                        else:
                            reason = 'melanoma, T2b'
                    elif breslow_thickness>2 and breslow_thickness<=4:
                        if ulceration==0:
                            reason = 'melanoma, T3a'
                        else:
                            reason = 'melanoma, T3b'
                    elif breslow_thickness>4:
                        if ulceration==0:
                            reason = 'melanoma, T4a'
                        else:
                            reason = 'melanoma, T4b'

                else:
                    reason = 'melanoma, breslow not found'
        elif 'EMPD' in text['type']:
            letters='EMPD recommending mohs'
            treatment = 'mohs'
            reason = 'EMPD Mohs'

        elif 'bcc' in text['type']:
            if text['margins_clear']==1 and text['ic']<1:
                letters='bcc out'
                treatment = 'out'
                reason = 'margins clear not IC'
            elif text['is_mohs']==1:
                letters='bcc recommending mohs '+text['mohs_subtype']
                treatment = 'mohs'
                reason = text['mohs_reason']
            elif 'infiltrative' in text['type'] or 'micronodular' in text['type'] or 'morpheaform' in text['type']:
                letters='bcc needs excision'
                treatment = 'excision'
                reason = 'bcc infiltrative/micronodular/morpheaform'
            elif 'superficial' in text['type'] and text['max_lesion_size']>10:
                letters='bcc needs excision'
                treatment = 'excision'
                reason = 'bcc lesion>10 cm'
            else:
                letters='bcc need ed&c'
                treatment = 'ed&c'
                reason = 'bcc not mohs not infil/micornod/morph <10 cm'
                
        elif 'scc' in text['type']:
            if text['margins_clear']==1 and text['ic']<1:
                letters='scc out'
                treatment = 'out'
                reason = 'margins clear not IC'
            elif text['is_mohs']==1:
                letters='scc recommending mohs '+text['mohs_subtype']
                treatment = 'mohs'
                reason = text['mohs_reason']
            elif 'well-differentiated' in text['best_diagnosis'] and text['max_lesion_size']<0.6:
                letters='scc needs ed&c'
                treatment = 'ed&c'
                reason = 'scc well-diff <0.6 cm'
            elif 'in situ' in text['type']:
                letters='scc needs ed&c'
                treatment = 'ed&c'
                reason = 'scc in situ'
            else:
                letters='scc need excision'
                treatment = 'excision'
                reason = 'scc not mohs not in-situ not well-dif <0.6 cm'
        else:
            letters='Review'
            reason = 'malignant other needs review'
    else:
        letters='Review'

    return letters, reason, treatment


def is_mohs(text):
    mohs_ind = 0
    mohs_reason = ''
    if text['region']=='H':
        if 'bcc' in text['type'] or ('scc' in text['type'] and 'in situ' not in text['type']):
            mohs_ind=1
            mohs_reason = 'bcc/scc region H'
        if 'melanocytic' in text['type'] and 'in situ' in text['type'] and text['face_scalp']=='Y':
            mohs_ind=1
            mohs_reason = 'melanoma in situ on face/scalp'
    if text['region']=='M':   
        if 'melanocytic' in text['type'] and 'in situ' in text['type'] and text['face_scalp']=='Y':
            mohs_ind=1
            mohs_reason = 'melanoma in situ on face/scalp'
        if 'scc' in text['type'] and 'in situ' not in text['type']:
            mohs_ind=1
            mohs_reason = 'scc region M'
        if 'bcc' in text['type']:
            if 'superficial' not in text['best_diagnosis']:
                mohs_ind=1
                mohs_reason = 'bcc superficial region M'
            else:
                if text['max_lesion_size']>0.6:
                    mohs_ind=1
                    mohs_reason = 'bcc >0.6 cm region M'
    if ('bcc' in text['type'] or 'scc' in text['type']) and (text['ic']==1):
        mohs_ind=1
        mohs_reason = 'bcc/scc IC'
    if ('scc' in text['type'] and 'in situ' in text['type']):
        if text['thb']=='Y':
            if text['max_lesion_size']>=2.0 or 'deep edge' in text['diag_no_comment'] or 'follicular' in text['diag_no_comment']:
                mohs_ind=1
                mohs_reason = 'scc in situ thb >2 cm or deep edge or follicular'
    if text['region']=='L':
        if 'bcc' in text['type']:
            if 'micronodular' in text['best_diagnosis'] or 'morpheaform' in text['best_diagnosis'] or 'infiltrating' in text['best_diagnosis']:
                if text['max_lesion_size']>0.6:
                    mohs_ind=1
                    mohs_reason = 'bcc micronodular/morpheaform/infiltrating >0.6 cm region L'
            if 'nodular' in text['best_diagnosis'] :
                if text['max_lesion_size']>2:
                    mohs_ind=1
                    mohs_reason = 'bcc nodular >2 cm region L'
        if 'scc' in text['type']:
            if 'in situ' in text['type'] :
                if text['max_lesion_size']>2:
                    mohs_ind=1    
                    mohs_reason = 'scc in situ >2 cm region L'
            elif 'superficial' in text['best_diagnosis'] or 'well-differentiated' in text['best_diagnosis'] :
                if text['max_lesion_size']>2:
                    mohs_ind=1    
                    mohs_reason = 'scc superficial/well-diff >2 cm region L'
            elif 'moderately' in text['best_diagnosis'] or 'poorly differentiated' in text['best_diagnosis'] :
                mohs_ind=1 
                mohs_reason = 'scc moderate/poorly diff region L'
    return mohs_ind, mohs_reason




def mohs_subtype(text):
    mohs_num = ''
    if text['is_mohs']:
        if text['red zone']=='Y':
            if text['max_lesion_size']>0.4:
                mohs_num='complex'
            else:
                mohs_num='general'
        if text['region']=='H':
            if text['max_lesion_size']<0.4:
                mohs_num='simple'
            elif text['max_lesion_size']<1.0:
                mohs_num='general'
            elif text['max_lesion_size']>=1.0:
                mohs_num='complex'
        if text['region']=='M':   
            if text['max_lesion_size']<1.0:
                mohs_num='simple'
            elif text['max_lesion_size']<2.0:
                mohs_num='general'
            elif text['max_lesion_size']>=2.0:
                mohs_num='complex'
        if text['region']=='L':
            if text['max_lesion_size']<1.5:
                mohs_num='simple'
            elif text['max_lesion_size']<2.5:
                mohs_num='general'
            elif text['max_lesion_size']>=2.5:
                mohs_num='complex'
    return mohs_num

def check_negation(text):
    x=0
    if re.findall('no residual tumor|no evidence of '+text['best_diagnosis']+'|not '+text['best_diagnosis']+'|no residual '+text['best_diagnosis']+'|no '+text['best_diagnosis'], text.diag_no_comment, re.IGNORECASE):
        x=1 
    return x
    
def margins_clear(text):
    x=0
    if re.findall('widely free|clear in reviewed section|clear on reviewed sections|borders free.*involvement|edges.*free.*involvement|edges.*uninvolved|edges clear|edges.*do not appear.*involved|margins free|borders appear free|completely excised|borders free of tumor|border free of tumor|borders .*free.* involvement|edges are clear|margins.*uninvolved|edges free of tumor|borders clear of tumor|margins are uninvolved|inked edges free', text, re.IGNORECASE):
        x=1
    return x



def classify_letter_types(text):
    t = str(text).lower()
    types = ''
    treatment = ''
    if type(t)==str:
        if 'nevus' in t and 'excision' in t:
            types='benign nevus'
            treatment = 'excision'
        elif re.findall('benign|b9|ak|keratoses|nevus|actinic keratosis|wart|anat', t):
            types='benign'
        elif re.findall('re-excision|excision', t):
            types='reexcision'
        elif re.findall('scc|ssc|squa.*carcinoma', t):
            types='scc'
        elif re.findall('bcc|basal.*carcinoma', t):
            types='bcc'
        elif re.findall('melanoma', t):
            types='melanoma'
            
        if re.findall('mohs|excision|out|ed&c|edc|curettage|treated|efudex|cryo', t, re.IGNORECASE):
            treatment = re.findall('mohs|excision|out|ed&c|edc|curettage|treated|efudex|cryo', t, re.IGNORECASE)[0]
        elif re.findall('no further treatment|already treated|no treatment needed',t, re.IGNORECASE):
            treatment='out'
        return types,treatment
    
def batch_predict(df2, am, diagnosis_type):
    df = df2.copy(deep=True)
    df.rename(columns={"Order_Results_Comment": "SPECIMEN_NOTE", "Specimen_Source": "PART_DESCRIPTION","MC_Specimen_ID":"BLOCK_INSTANCE"}, inplace=True)
   
    #test
    df['SPECIMEN_NOTE'] = df['SPECIMEN_NOTE'].str.replace('\n|;',' ')
    df['BLOCK_INSTANCE'] = df['BLOCK_INSTANCE'].str.strip()
    df.sort_values(['Order_ID', 'BLOCK_INSTANCE'], inplace=True)
    df.drop_duplicates(subset=['Order_ID','BLOCK_INSTANCE'], inplace=True)
    
    df['PART_DESCRIPTION'] = df['PART_DESCRIPTION'].str.lower().str.strip().fillna('')
    df['BLOCK_INSTANCE_NEXT'] = df.groupby('Order_ID')['BLOCK_INSTANCE'].shift(-1).fillna('')
    df['PART_DESCRIPTION_NEXT'] = df.groupby('Order_ID')['PART_DESCRIPTION'].shift(-1).fillna('')

    df['note'] = np.where(df['SPECIMEN_NOTE'].str.split('FINAL DIAGNOSIS.').str.len()>1, df['SPECIMEN_NOTE'].str.split('FINAL DIAGNOSIS.').str[0],'')
    df['final_diagnosis'] = np.where(df['SPECIMEN_NOTE'].str.split('FINAL DIAGNOSIS.').str.len()>1, df['SPECIMEN_NOTE'].str.split('FINAL DIAGNOSIS.').str[-1],'')
    

    df['sample_size'] = df.groupby('Order_ID').BLOCK_INSTANCE.transform('count')
    
    df['ic'] = (df['Is_Transplant_Patient']==1)|(df['Immunocompromising_Medications_Flag']==1)
    df['diag'] = df.apply(find_diagnosis, axis=1)
    df['note_part'] = df.apply(find_note_part, axis=1)
     
    df['part_from_note'] =  df.apply(lambda x: find_best_part(x.diag, am.best_match.unique()), axis=1)#df['SPECIMEN_NOTE'].apply(part_from_note)
    df['part_final'] = np.where((df.PART_DESCRIPTION=='')|(df.PART_DESCRIPTION=='skin')|(df.PART_DESCRIPTION=='other'), df.part_from_note, df.PART_DESCRIPTION)
    df['part_final'] = df['part_final'].str.replace('-.*|\/.*|\(.*|//.*','',regex=True).str.strip()
    part_look_up = pd.DataFrame()#columns=['match', 'EpicID'])
    part_look_up['part_final'] = df.part_final.unique()
    part_look_up['best_match'] = part_look_up.apply(lambda x: find_best_part(x.part_final, am.best_match.unique()), axis=1)
    part_look_up = part_look_up.merge(am)
    df = df.merge(part_look_up, on='part_final', how='left')

    df['diag_sizes'] = df.apply(lambda x: find_size(x.note, x.part_final), axis=1)
    df['diag_no_comment'] = df.diag.str.split('comment').str[0].str[0:1000]

    choices = list(diagnosis_type.keys())
   

    temp = df.apply(lambda x: find_best_diagnosis_single(x.diag_no_comment, choices, diagnosis_type), axis=1)

    df['best_diagnosis'] = temp.str[0]
    df['type'] =temp.str[1]
    df['best_diagnosis_score'] =temp.str[2]

    df['breslow_depth'] = df['diag'].apply(breslow_depth)
    df['clark_level'] = df['diag'].apply(clark_level)
    df['severe_atypia'] = df['diag'].apply(severe_atypia)
    df['t_classification'] = df['diag'].apply(t_classification)

    df['section_count'] = df['note_part'].apply(section_count)
    df['biop_type'] = df['note_part'].apply(biop_type)

    df['re_excision'] = df['diag_no_comment'].apply(reexcision)

    df['diag_length'] = df.diag.str.len()
    df['max_lesion_size']= df.diag_sizes.apply(max_lesion_size)
    df['partial_lesion_flag']= df.diag_sizes.apply(partial_lesion_flag)
    df['comment_flag']= df.diag.str.contains('comment')

    temp = df.apply(is_mohs, axis=1)
    df['is_mohs'] = temp.str[0]
    df['mohs_reason'] =temp.str[1]

    df['mohs_subtype'] = df.apply(mohs_subtype, axis=1)
    df['margins_clear'] = df['diag'].apply(margins_clear)
    df['negative_diag'] = df.apply(check_negation, axis=1)
    df['letters'] = df.apply(select_letter, axis=1).str[0]
    df['treatment'] = df.apply(select_letter, axis=1).str[2]
    df['letter_reason'] = df.apply(select_letter, axis=1).str[1]
    
    df['triage_rec'] = df.treatment+' '+np.where(df.treatment=='mohs', df.mohs_subtype,'') + '\nReason: ' + df['letter_reason']
    df['diag_type'] = df.best_diagnosis+ '\nType: ' +df.type
    df['part_region_size'] = 'Region: '+df.region+'\n'+ 'Size: ' +df.diag_sizes + '\n' + df.part_final 

    df['Lesion_Destroyed_at_Biopsy'] = np.where(df['Lesion_Destroyed_at_Biopsy']==0,'No', np.where(df['sample_size']==1, 'Yes', 'Maybe'))
         
    bad_matches = ['part not found', 'Separate report','See comment, needs review','Poor diagnosis match','Negative diagnosis, needs review','Diagnosis not parsed','Descriptive, needs review' ]
    df['diag_type'] = np.where(df.letters.isin(bad_matches),'Needs Review:\n'+df['diag_type'], df['diag_type'])
    df['triage_rec'] = np.where(df.letters.isin(bad_matches),'Needs Review:\n'+df.letters+'\n'+df['treatment'], df['triage_rec'])



    return df 


def get_epic_oauth_token(config):
    
    secrets = SecretProvider("mysecrets")
    callout = WebCallout("webcallout")
    
    message = {
      "iss": config['iss'],
      "sub": config['sub'],
      "aud": config['aud'],
      "jti": str(uuid.uuid4()),
    #  'iat': int(datetime.now(timezone.utc).timestamp()),
      'exp': int((datetime.now(timezone.utc) + timedelta(minutes=4)).timestamp())
    }
    private_key = secrets.get(config['key_path'])
    compact_jws =  jwt.encode(message,private_key,algorithm='RS384')

    headers = CaseInsensitiveDict()
    headers['Content-Type'] = 'application/x-www-form-urlencoded'

    data = {
          'grant_type': 'client_credentials',
          'client_assertion_type': 'urn:ietf:params:oauth:client-assertion-type:jwt-bearer',
          'client_assertion': compact_jws
        }

    x = callout.post(config['aud'], headers=headers, data=data)
    token = x.json()['access_token']
    return token

def set_sde(data, token, sde_dict, config):
    #add logic to pull sde and only write if no value was there
    callout = WebCallout("webcallout")
    sde_map = map_sde_values(data, sde_dict)
    results =[]
    for key in sde_map.keys():
        body = {"ContextName":"ENCOUNTER","EntityID":sde_map[key]['MRN'],"EntityIDType":"MC","ContactID":sde_map[key]['CSN'],"ContactIDType":"CSN","UserID":config['UserID'],"UserIDType":"External","Source":"","SmartDataValues":sde_map[key]['SDE']}

        headers = {
                'Authorization': f'Bearer {token}', 'Content-Type':'application/json'
        }
        json_data = json.dumps(body)
        response_set = callout.put(config['sde_set_url'], json_data, headers=headers)
        results.append(response_set)
    return results

def map_sde_values(df, sde_dict):
    qq = {}
    data = df[['MRN', 'Patient CSN']].drop_duplicates()
    for i, row in enumerate(data.iterrows()):
        qq[i] = {'MRN': row[1].MRN.replace('-',''), 'CSN':row[1]['Patient CSN'], 'SDE':[]}
        temp = df[(df.MRN==row[1].MRN)&(df['Patient CSN']==row[1]['Patient CSN'])]
        qq[i]['SDE'].append({"SmartDataID":"DERM#385","SmartDataIDType":"SDI","Values":[temp.shape[0]],"Comments":[]})
        for row2 in temp.iterrows():
            sde_block = sde_dict[row2[1].BLOCK_INSTANCE]
            qq[i]['SDE'].append({"SmartDataID":sde_block['Anatomical Site'],"SmartDataIDType":"SDI","Values":[row2[1].part_region_size],"Comments":[]})
            qq[i]['SDE'].append({"SmartDataID":sde_block['Diagnosis / Type'],"SmartDataIDType":"SDI","Values":[row2[1].diag_type],"Comments":[]})
            qq[i]['SDE'].append({"SmartDataID":sde_block['Treated at Visit'],"SmartDataIDType":"SDI","Values":[row2[1].Lesion_Destroyed_at_Biopsy],"Comments":[]})
            qq[i]['SDE'].append({"SmartDataID":sde_block['AI Recommendations'],"SmartDataIDType":"SDI","Values":[row2[1].triage_rec],"Comments":[]})
    return qq

    
