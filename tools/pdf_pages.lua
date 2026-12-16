local document = assert(pdfe.open(arg[1]), "PDF illisible : " .. arg[1])
print(pdfe.getnofpages(document))
pdfe.close(document)
