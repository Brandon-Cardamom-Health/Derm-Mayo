# Basic Imports
import os
import numpy as np
import pandas as pd
from typing import Optional
import dermpath_functions as dp

# Interconnect Schema handling
from parcel import Parcel
import json

from epic_lib.cloud import (
    SecretProvider,
    WebCallout
)

from epic_lib import (
    get_logger
)


def value_dict(series: Optional[pd.Series], name: str = "Values", replaceNaN: bool = False) -> dict:
    """
    Simple wrapper to add items to output json spec. If a value can be NaN, we should replace with None.
    """
    if replaceNaN:
        return {name: [None if np.isnan(i) else i for i in series]}
    return {name: list(series)}

#how many "others"
def other_replace(x):
    if sum('Other'==i for i in x['Specimen_Source'])>0:
        if sum('Other'==i for i in x['Specimen_Source'])==x['Specimen_Description_len']:
            return [i if 'Other'!=i else x['Specimen_Description'][j] for j,i in enumerate(x['Specimen_Source'])]
        else:
            return x['Specimen_Source']
    else:
        return x['Specimen_Source']

def predict(data):
    os.chdir('/home/eccp/')
    logger = get_logger()
    
    ordered_columns = [
        ('Age_at_Encounter', 'float'), 
        ('Basal_Cell_Carcinoma_History','int'),
        ('Charge_Summary_UBC','int'),
        ('Immunocompromising_Medications_Flag','int'), 
        ('Is_Transplant_Patient','int'), 
        ('Lesion_Destroyed_at_Biopsy','int'), 
        ('MC_Specimen_ID','object'), 
        ('MRN', 'object'), 
        ('Melanoma_History', 'int'), 
        ('Order_ID', 'object'), 
        ('Patient CSN', 'int'), 
        ('Order_Results_Comment','object'), 
        ('Other_Malignancy_History', 'object'), 
        ('Patient_Name','object'), 
        ('Provider_Name', 'object'), 
        ('Specimen Source','object'), 
        ('Specimen_Description', 'object'), 
        ('Specimen_Source','object'), 
        ('Squamous_Cell_Carcinoma_History','int'),
        ('Current_Environment', 'int')]
    
    
    
    # unpack_input() separates metadata (chronicles_info) from the dataframe of features
    df, chronicles_info = Parcel.unpack_input(data, ordered_columns)
    
    #set env var, PROD/TEST/POC based on column in report
    with open('DermTriage/src/config.json') as f:
        if df['Current_Environment'].max()==0:
            envmt = 'PROD'
        elif df['Current_Environment'].max()==1:
            envmt = 'TEST'
        elif df['Current_Environment'].max()==2:
            envmt = 'POC'
        else:
            log.exception(f"Error setting envirnoment")
        config = json.load(f)[envmt]
    
    secrets = SecretProvider("mysecrets")

    patient_key = secrets.get("test")
    print(patient_key)
    # We will leave chronicles_info alone, as it just carries the jobs metadata through to the end.

    ########################################################################################
    ####    Impute and Transform the raw feature values                                 ####
    ####                                                                                ####
    ####    Note:   Usually this would be a part of the model pipeline but              ####
    ####            to keep things simple we will do this directly in code              ####
    ########################################################################################
    
    df['MC_Specimen_ID'] = df.MC_Specimen_ID.str.split(r',(?![^()]*\))')
    df['Specimen_Source'] = df.Specimen_Source.str.replace(', Specify in Comments','', case=False).str.split(r',(?![^()]*\))')
    df['Specimen_Description'] = df.Specimen_Description.str.split(r',(?![^()]*\))')
    df['Specimen_Description_len'] = df['Specimen_Description'].str.len()
    df['Specimen_Source'] = df.apply(lambda x: other_replace(x),1)
    
    df['lengths_match'] = (df['Specimen_Source'].str.len()==df['MC_Specimen_ID'].str.len())
    
    df_exp = df[df.lengths_match==True].apply(lambda x: x.explode() if x.name in ['MC_Specimen_ID', 'Specimen_Source'] else x)
    df_exp = df_exp.append(df[df.lengths_match==False].apply(lambda x: x.explode() if x.name in ['MC_Specimen_ID'] else x))
    
    
    dfw = pd.read_excel('~/DermTriage/src/diagnosis_terms.xlsx',  header=None, engine='openpyxl')
    dfw[0] =  dfw[0].str.lower().str.strip()
    dfw.drop_duplicates(subset=[0],inplace=True)
    diagnosis_type = {}
    words = dfw[0].dropna().values.tolist()
    dfw.set_index(dfw[0].str.lower().str.strip(), inplace=True)
    for w in words:
        try:
            diagnosis_type[w.strip()] =(dfw.loc[w][1].lower()).strip()
        except:
            pass
    am = pd.read_csv('DermTriage/src/anatomy_mapping_region.csv')
    
    try:
        df_exp_results= dp.batch_predict(df_exp, am, diagnosis_type)
    except ValueError as error:
        log.exception(f"Error in batch prediction and the error was {error}.")

    
    #testing save results, remove final
    df_exp_results.to_csv('DermTriage/test_df.csv')
    print('saved results')

    # Though multiple keys are allowed within the "Outputs" node, the one that you'd like to
    # display (e.g. the score, or probability of the positive class) is specified by the
    # the score_displayed parameter in Parcel.pack_output().
    #
    # Note that the key specified in score_displayed is what end users will read.
    formatted_predictions = {
        "Output1": value_dict(df_exp_results.treatment, "Treatment", replaceNaN=False)
    }
 
    added_features = {
        "DiagnosisType": value_dict(df_exp_results['diag_type'], replaceNaN=False),
        "AIRec": value_dict(df_exp_results['triage_rec'], replaceNaN=False),
        "SampleID": value_dict(df_exp_results['BLOCK_INSTANCE'], replaceNaN=False),
        "AnatomicPart": value_dict(df_exp_results['part_region_size'], replaceNaN=False),
        "LesionDestruction": value_dict(df_exp_results['Lesion_Destroyed_at_Biopsy'], replaceNaN=False)
        
    }
    


    return_value = Parcel.pack_output(
        mapped_predictions=formatted_predictions,    # Dictionary with display names corresponding to predictions per sample
        # The output key you'd like end users to look at (e.g. the positive class name)
        score_displayed="Treatment",
        chronicles_info=chronicles_info,             # Metadata that should be passed through
        #feature_contributions=feature_contributions,
        # This optional parameter can be configured to be displayed in hover bubbles, etc.
        additional_features=added_features
    )
    #write to SDE/add try/except error handling
    with open('DermTriage/src/sde_json.json') as f:
        sde_dict = json.load(f)
        
    try:
        token = dp.get_epic_oauth_token(config)
        try:
            results = dp.set_sde(df_exp_results, token, sde_dict, config)
        except:
            logger.exception("Error: Could not set SDEs")
    except:
        logger.exception("Error: Could not connect to Epic Oauth, no token returned")
    
    
    return return_value


        
