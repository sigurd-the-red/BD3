import pandas as pd
d=pd.read_csv('data/MICRODADOS_ENEM_ESCOLA.csv',sep=';',low_memory=False)
d=d[d.NU_ANO.between(2009,2015)]
c=['NU_MEDIA_CN','NU_MEDIA_CH','NU_MEDIA_LP','NU_MEDIA_MT','NU_MEDIA_RED']
d=d.dropna(subset=c)
d['GERAL']=d[c].mean(axis=1).round(2)
d=d[['NU_ANO','SG_UF_ESCOLA','CO_MUNICIPIO_ESCOLA','NO_MUNICIPIO_ESCOLA','CO_ESCOLA_EDUCACENSO','NO_ESCOLA_EDUCACENSO','NU_PARTICIPANTES']+c+['GERAL']]
d.columns=['ano','uf','cod_mun','mun','cod_esc','escola','n','CN','CH','LP','MT','RED','GERAL']
d.to_csv('data/enem.csv',index=False)
print(len(d))
