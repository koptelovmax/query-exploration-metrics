import itertools
import unittest
import numpy as np
import ensembles_dolap as ens

class Separation(unittest.TestCase):
    def test_exhaustive(self):
        rng=np.random.default_rng(42)
        labels=np.array([True,False,True,False,False])
        features=list('abcde')
        for trial in range(5):
            x=rng.random((5,5,5)); x=(x+x.transpose(0,2,1))/2
            x[:,range(5),range(5)]=0
            for criterion,alpha in ens.SCORE_ALPHA.items():
                for fs,global_rep,upper in ens.optimums(x,features,labels,criterion):
                    def reference(sub):
                        mat=x[[features.index(f) for f in sub]].mean(axis=0)
                        ee,nn,en=[],[],[]
                        for a,b in itertools.combinations(range(5),2):
                            (en if labels[a]!=labels[b] else ee if labels[a] else nn).append(mat[a,b])
                        e,n,b=map(np.mean,(ee,nn,en))
                        return b-(1-alpha)*(e+n)/2-alpha*max(e,n)
                    best=max(reference(sub) for sub in itertools.combinations(features,len(fs)))
                    self.assertAlmostEqual(reference(fs),best,places=9)
                    self.assertAlmostEqual(upper,best,places=9)
                    for method in ('js','gini'):
                        _,stats=ens.distances_and_scores(x,fs,features,method,labels,criterion)
                        self.assertAlmostEqual(stats['M'],best,places=9)
    def test_complementarity(self):
        # Two features with opposite within-group dispersion: hybrid can prefer their combination.
        labels=np.array([True,True,False,False]);x=np.zeros((2,4,4))
        for i in range(2):
            x[i,:2,2:]=x[i,2:,:2]=.8
        x[0,0,1]=x[0,1,0]=.6
        x[1,2,3]=x[1,3,2]=.6
        for criterion,k in [('equilibre',1),('hybride',2),('historique',2)]:
            winner=next(fs for fs,rep,_ in ens.optimums(x,['a','b'],labels,criterion) if rep)
            self.assertEqual(len(winner),k)
