#!/usr/bin/env python3
"""Sync adapted DeepGEMM-Ascend to ModelArts NFS and build plain + d7 on worker-0."""
import argparse
import base64
import gzip
import json
from pathlib import Path
import subprocess
import sys
import tempfile

BASE_COMMIT = "1827f4935b97df298afcaa0df541cbb6e7c0aab2"
REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
PATCH_B64 = 'H4sIAAAAAAAC/709a3PbNrbf/SsQdtKKkUTrYcuyHGfbJrm7mds02Tbt3hmthkNJlM1riVT5SOKm/u/3PAAQIClZTnLX00YiCBwAB+eNA2gZrVai272KchEcL8Nw61+Fm81xFC/WxTI0SjbhVbBJQn+bJOtwebxINvMoDo/zaBOu4Yt3vd2K+ZdCOIriZfhR9Jbjs5PFyvPCcLAc91ai3+uNTk6Out3ul4/yqN1uf4WRfv+96J52zkQb//n++yPxjYQjni6yfBnF+bMjcSTiYBNm22ARCg1+MrHhTyayA/HpqBvF2INYJHGWhx+3qSgA0nDg5+LmXQpg3oZhmolL0R91ZMmPQb64Drns4qh9KIDRSR3A6OTiSGR5WixyQaX0HoYl8A8BjU4AUJp8yDoiDYPlrb8JspuOWEVplvvzIlrnHbEOyu+LZHvrz8OrKJbfl0kcdsRyrgrhWxgvLyo9MLxtsl53xCbKshD6W/wRYqd5lIZQH9E/GCL+4d8xLIAa9zu5SDjq42MRBotrT7xNwyxM34civw5FsMiLYC1BbcI4F7BAscgSevuPJMvFAp7fh2m0uhXbIEqj+MrTiPlnERahhRjfv9r4vu75iUiKHLAZF+v1Nk8vjrpqbrQMW+ggXML7HqJks12H+rFEKT8HeR5utjkuTQ+W9lAwO5rx2lldNOOd1o5BlWvJz+XCyOYKA0G0SNIQsPA+iZaCWrT0WLM8uAqXLuBr+aXiJg3ibJuk+RfIGxOEFDjj1TAYLU48bxGOl8PFyZcLHKuTz5c4Fhik+f5ohETPHyXVE1EqelR/89s8JEaFdQjTLRC8v4D1fCrpFZdn7OdPnrWydOF2RPZH99k6WQTrd8lNGL9auhco1FbLcCVevHz51v/7y9ev/edvXv/46ueX/ouzsi9gszfx+lYE4hekLvGvX169eymSmPhpGeSB+IOGtwjSNAJBE4iTLo4NeOt2nQRLjzkE/6KVaNGwxeWlOCnEt9+C3MwW3haklg/IuBFPTTnmihy/ewZV/wVysBBPn1baST74an0olvnUv2vqTHwDUi1alTgC5BcpCJlivonyVhYCRuJF6EoGvLMZA8aWZztowl9GsObRvAB2l0zwkOqS4Fdn89X5fOR5495i1Dsf2wT/IIBM3A9qgoQ8GnZGoj0a1sn41RJkcpQjpXzSUvfNNo9ApZm6iERLHCdLVn4dgV95AVl2IS3r54tKQ1hIYAofmQteD85HPWiyTDZBFHPzHLkAIY/x+xaBgM69jpYwPPh+2h/UZDL3CFo3TEn69qudZtdBqqV09F4p8ghGEvD8YCjQHWgS1iH9cW3gH4J0U2yl4Iceb/xgHV3FjII1EKlfEJge/snGc1gPQdV8VIjwGrAashYd93EhxgNrISroZgr+owCF2XokMRcsl6mHeua2BcLDQTUNelLiVeDbMMscReEmBMLmMxgvsh49PL0U28nk5nXw8R0+QrHEVPniVyp4ybjt2IIO/5wofg8zXBLAY26OvbervduLpIZhl5bd/oTlqteyE6reldUbJykJBUDLb4+BxwYnKHNg4RxZuCnA2piDTYL6HGgeTJRNsc4jUOciWVGLHSgk4oRx/vbq53dAF69/+B/RFYMCQNM7sAkKsGwSsGJWa7DXxLtN8LERFNGhQgM9lLP/4dXvz0GtZwB6SIJyMZlcpUmxzaiZ62Ug5qCcVdNggJTUH5wwKUlLVJHSNkizsAVULIL0agG0C0v05Ak+vHermitcZyHJ6ZvwFjHmdLs8Y8cViac5M744oNn2RjYiFj6gCS8NNdLcHhuEtKNZhSSgdVUcHNC3oltorWXFAc1wMaiRFCoHNCllDjW0RFDMkqF/OuoMerCip+edk1NjSYGiAiXMSisv3CaL644h7JIiXYRGAZGk8ZwnR6D5hJbxv8bBNrtOcqAGQrbyRFDI/boNF6pcS7Qo83kQxuqUwyG8V96QlctvfLJlm96v1kHzW4JLAkC+uJN4VjSe8KcsBSb6pYifJ/EquhJpEX+6q8ryeI5zQxstQeXo8+OFmj64hu/DRZ6kTzUOngmq42fwXfVjVlSTeAalSQpmt7bRFXZb5BqqIX8rkk4580UArmqU37pioubSSizuTDyaf5CHLVOYMEzLQxSGkaR49k48kax4Udp8tbaECpZfl6JFsNokkQgLr0EY9QtXHBtFu6ExRgGOBbYtWprB/iZaDeO8p0PAT68wtUulWyAwyfjUNczguCoQdjcGr1S1erynlU2viyLNktRw+fBvBSUGg9Jb+Hhagyra7dA1+athWKFcVWNugEeEhgP+G5rdVaxYYyAgCZi5NAr88pRh8kP70sBvbSz2eEpGBGDgXebRgl0b9RJ8GmSKTRSXHNHiCXSxt47ZV3XEJF9KLvO2RXbtz4PFTevTKgBJ2hHwHwExMd/mIhrVXRXkXQUnZrtLiYWyyt1u0rCZwxxlFv1JPGn5OYrKa/jcuyqKDf5TC6NV+hetDZq03PZnCjIRqMPWZDfCtfxoQnXNlpK1LbOMLLIE7OL4VmRKw3FFyx6LdVfNeOPX7oWtK3ZWNynFGmoRe9s0yZNFsvbBOsxAyAte4bey+HcuNYQqNgJC2qIEASH5IUnXS7T6Ew/dK/5mFDLNdTQdld+AS9BGZR3QMYzzwzsgFWJJrwd1KRr/lKnXEYNh76TDKhUs5pbW0KABOqJ3V8UkmCH+JtgyBjfBDfu+WNQCd0z/x5ZZXWMGRZ6I7TqQS4CBPFg2H6Z6Q1Fjfx3cwkK2NH46aIJv0+g9aGAf6TAz38luXBkf7fc7/VOMkJ7jZ+ndGYZWDRMwijS8guX3t3lqkl+Agi/1OJCBE3SnWm/mpNjZYGBLuy1uZqjEuHa0bIHhd2PO/+5INGupOUuiOcghiXzUTnMUPN260LHtQORT9GUq5lR3j1YjO8+0VUpgfwNg3Qq7TcQc59poejRAV4LaBFriichzYphJ1psqTnf29HlCl4fWZQTslbklqYJfjna4JQ2n81lj/drKYG2vyWTfNxtsIy1ui0yfwHh5EBh6Q1olCgW6S72y3APxn4UwOyCfSxt9+PdJuizzjrVA0pCxC5Veka+a0Uy4dJXCaVBd9/VI82WxtqsPo4pf7U80qniOdzFbbYCtGJ/AVJsaUzUsRb6TqMwZMBu1Af5EtPQDGs0mCbsX93Z3s7M7E+zjKtg9Nom2kRU9lf4dAru41545EAPYw4Q/jh8wvHtmTfBq0xXN8EidkMCqyBx0RZMPL4AltJBRijU3babyW99b3cF0wDKtiW6TB+G9zYGgI4i8YZGkHG5oieN8Iv5kpVdRN/2RqW7+pDH96efROvQxau8zS7ewiw6G0tR8WIGj8PqsWLp/nWS5t3hQQF23kVH1837vZBieeV54NgrC8DOj6iXUh4XWy3ao/IdD2p3Gj3NW/WWQADD6PNlsnl8HcRyukSqeCbJdFlyStX4B3RBtwm/RyMEvHUlg+WQijQcZutm5QfTulx+evzzq7n/v//Tq7/94d9Tet83Uph1FMHni3KedGBnAYET4ChH0ajJ5U+RgQcG4w0WSLtWwKdYIMMJV9NEIQJFFSR7NN+Ea3CUYA4BatvaO1j0SX3lEFGD5BmN0Xx10h2nh9ByIoD0c9ZkWvnonrG+iEOxzJ4qhOu3zOx2x9MpHJUJkPRBMBRi44SbKqaLxXKmZ0AhKkMazUihsR8vUhumsZQ4SUzA6FX3wRICoBW9KebN2e6KLBwHRko3YjFC7ajmdfzuPs387kykMGwGY6s/WzhFr5wi0M9j3xu4jqunI3RXRMZrRmDFEvxOGJYGtcT7OHq/XBQwyAlXhdByQ+45TsT/iLLoC3hDrJL6if561aPbTaOaaysECPNMe7h27JCdDcElGon0yHOKnosXwY7gAEbZP7JTxSv5iMo1WgDrhhXQ+mdE+OLvzUO4Ayl3ZbqkxabhBmga32jQGH3DwDF8jA5RGOe80dirme8fSzFVt1CnXW73Qjqp8RoetfCrD8GXZajsclE/pJpN+874JDL/aBNrVCVRd7685r5KKpIfqoXNbesMyo+HmLScOvJHWfUPwogRs7JEaHai3vJta1pYbqB0hSXEyITGoetaz03up5JDf/OsPTqMyeuB9MtohA1ZaR7gVYlCk2UMwB+NGxmKUFU+MbnpeKJ3QIONW3lWQX4dpS62y6yKTqDgU1b281DTQEQ7tg6MpgYWr6Krg9cD0qg2O3Lkv3YMo2ehDY1CGZbA7S+ygMDKpAWv0R4VZrHbyLsXglN4wue3p5enn9/IMPCzsohb7MeMW0NpurLYAecefXj2yad4qQqLGTqpuziODzml/GwkCoVb4TTgvzlQ4MaMEmlWxXnc/RMv8Wrx8CzLzx18BV6B5kxWYxE6Db/FVuuqPuj+8+l28S7b/PRL/wKmLH/+rb/Vr5bhYYl9RzY+/vfrphUDKu3xciA9/hPiBDIGfrO+pBAeIXwxWu3z8Z/Hv2DHkA7srDZ6PyX4218kH7kkzYRNny4jZ6WBMKZ3DXqff+2Lt1KyzUZqFvFGjvj+1KBjVNb+o7Yub8oDtMUrlgGlkU24yu2hqQbEYxAl1rHsl/EhcMZLwdY2bxF9/iUfc+uKrWPTmAHGX4lGz5UlxCp+SB7OWMj9lAKXqxfKcOnKSejpu436FafoquE7DNPxXP//+w0+vXhhkKOUQst3DfIb/8JzFF8+ZORztK+KMEbDEAFhjdIqfX4s1KtKeB0YU6fNu46UoH75VRK98hVJ9WAW7gvxCODR/DGocm1kyD9OBB6+iyhfX+Db5DQ2oBXrtIBYzyzJwG6Nye9fvxZm5bO0vG2WF1B807PbnDruJw2rLR0pmtVoX2TVGtMEPbKpl0JPcrtVpW6Dw5qwnOFMVBDPTgUKCUwV4Z6/EPdOpYf+++o3T/nzBciiTG8x9eLBMH3/Y3t4XlTKqytDYYtDvDYYnnne+CBYnYfCA0JgJ7ICImFmdgh9jin2MOfSBrA1ewhqIuLVK1iw3QZ4CLStXoPRV3MmRmbyLQghjXkddhEJJ1UBWWYv4Q4nhClNMjtoHV+6wE3/ZH6mOHcd5jfSK+cV5FLPFnszxLINM1soT80wDp1yJX/8pgngpaZwI3gNITMlAWRg+pWG44tElPQEGrsIW9OsiS6zDuPUpnTrkOTmzqZOGqzDFfGVnRsZMCvORUgHmVICmcu8IVn/C5L+nE465fXk/5TZsEGWh+B3fv0zTJG05r2J1IAJ7UcI9JPanvhimI5nnG/FbhhmYSAZo/cqc9TmohmWQ3k4E7tz/iomO0nDC0yEGSVAeGwOihPdyqWBBwUcLg0yJmw8xrPl1tBVRJoJMRlTmt9S1eKyIwpPplOedMaZTnpeUmxWbTZBi9kEaYuayptBmRLyWObkwbzIh1IyXhXbGF2mUR+DQg90HHQTFOl9GwBrriPaVpjNp3fPAoFIwdWAtYYJXGa4YKWdGCzwjusdMARyOuqQ1zgJcjcwtHVtp0NAy4BpnMBcQdVRMwYINLDXMzYqWcQiOgk7YZjdLwRg3yRKJCFMdl2ecO+q4EzuM9qXwFLsyRU9sSaxRPMVuZl6w3QI4DpmJY5R+PUN2s4y8ZLyILvbI0gj67Iq+ucaUzY6ZCXKUN+Ht5TrYzJdAwBMhUT3N8rSVurMpAZ65D5HydNjhgIMFuqI6tBcsg9HyzPNWp8vVae/0IRJegzpEvuvKxCW9Ewoo0ue5kaNKLo9lTbNF+su3uEG1M2kVEWzvEJQbHXtU8oszl8IAqobvPwdd67v6QJ8xHG1wyURMFV83U2cV6VnZrIbdReBMPYO212d1RdT7pV1zApM+6rggaXLfcccLrStaj1hcgJ/JX55Vgjyukrdk0F0c1ZxhFDWpp6Zbq/CE9nCxAuWDlIZxK5+GcZ7ezjCwtPQ4NOZjbJHjOtUiqhUl8kicHUwyXlA12k6gXQqGZDzD+xx4E0QvLNOf4XLmNs4Qh5h6Uus8u1RrY3lQWGfpzeUZTsDg0gvWax9VGPeFzntqe0zVzuxNCWMrGfElJrjlQjZHuHTrLhDVeVqZD/ZKL57BCz40yCOYVfvesbPBEUyMkdA3ub+BoRF8dus+TjnGKdaYNQ6pVukLhycHJYdY33U5cKyNi19WNnbGaFbWgHlaZhWck3xGAtgP/ZHFybLiI3PbjuWauel2UTvWVh0Ts4kFwnqm9+aY1RGSkz6dbjyxj5B8NeFZSz+7qx5tDjdJLneLugdQ5Y4lV57wg2ja5GojbLdBDFxyk8elJYbijCXDRWMz2qZR7Y7FuOAmZEDgY4UOqBdcaWrnKkTUTzoiPHU8pEfnfU7lAez/v8VSgwRFvtkC3hpEHL9C0o+TPFrd3kP6d+WRGGrZWPFuzyI+kPMVI+MRUphyvofvTc8ClszSvhwCQ1eCYl64RBdkn8hQ/P1mXlrEftOxzN0+/e4W0vA7CwfDeX/seePxcBEOzg8w/PbA3GMB7mlFjv4IyXEoD0aju0RHzvwgvcpaeMzsEjOblKFO71IvWC6xQoH3ALTKY2bgF9xuw8sIzytJv+hy7N7TcnvT2G60v508btbUErddJBHtaGwfOmuC0d/fuzxwZrZcXCfRIswuWz1KXR64JbDefmB0DK1xEHhyNlxvL53nXVxMgXtL8jhYH7xmcGWursWo7+yHb5xZa+ploDrJkxwveEAHHl07PGyPbrB0qVyiljM69no2YNl1H7UYgwrZt1akoo9wggs5BYyVif/dwYzCMEwaVj1A63AwU7MF4QBCS/RAkGDvassRlCRA8X8bDtCvNt/wUdI9Q9t9upTlWMMhU22M41D62Dn1WDsXCzRp+NHVji16rE4ZmlbnXHakTp6O+nvmRZUqUEf92YVIcDOcEpgwm34RXlNoLxNFhnd+pGGIFJftQrhx+NFGulVLnco2qhyzJz8hijo/QYo6Pyvlzzoo4sW1j/n9SFJZNUjQchhfqJQd88A6sFzL4ZPUXTxJDS9pCMbR6+pWqK6PcaFKfSwikHy+Xb3lpzogLQN52uwydOgFiThZvOVhavllUKjbsY1eNdFSUNWJqz4OLZuosjzIhF1KOaPppt7UkhSVNeap8GLq2fBjHZCUGbIaPxEACiR2KQ9EvTUyTQDQw3Sx3Fc/UA+XtaUODnqD8dnwzPMWJ6P+eDB8oA424B2of40WOgzT5zDMYKToHxtsr4MsJOrHU65JrniA/WqwpF6/efHy1ykG2GYqQLjmfepllFK+6m0L3yrVwBc2EMLpe1tgsLJFYFyP0CHrd2V2B8YtmRVBlhhSfgoShZOiYAWdAf4DBfCsGBKjaNSRvllCEba+duIqzINcVoP2GtxAClR9Vr1SUfPY4HSkq9IJ9VpF4jlVSZ9Ir1TTXGjYDNXz55Um1mto2ZfN5BnySm3Jc301EOvAeKWuxX2kRrV2MZpFGb0ztIkFkwlkagKbydiyugGj0q3mVbtLWb3enYajulIxV5lfZ12uUenLeGmgrry4o7qKWtyMemp5DqVMpEJ+cA+j0HK7u9vdr0Q6RhWpNxCi1BfwDsNZyy4wonzDvOkaeY2mzewAMTMXSap15KOmTgfJk8skQTl91USjyAEcOXYXFkXhQJqog4esqcCspla2MnJbiDt9HolR2qXAP5Riqh80L4nHnDf2pNVkOXsuJjVp4gCL62qywZjHihUVaSCOlp6Un4096lWrs/Y+JFo6sYo6pessEDbCCMOm0rsPeyzB+bijpnvTSkKekNXwK1gIV+DqpXSUJMFzNQix3EfCnSK0A7Ht1AGdBH5LBkwzm8hw0jlrpRFop+EhWqncR5MZLbyTtnJeyQyCZLEotkG8uLW2YS9EBibmJ2vIx+I7Xdn73yyJv7tT9udNmMYhBmf4i4+Rc9JZHTwmHK1A+ZrbbLIVxjzk/g6ekpULuJlSaifUmpSbTq3KSFaIm5X/iep/h/W/m905Hdl/p55tcs9fE/d1RM+t53/c82fmBffcxrydvess0zMMtODkJoK3i6dV9p/IfWXa5OE6CNbArNp8lIB5mxXhPnmilgbVPNL1RNiSFy9BIlGq3tiCluTrhOyXGsIdXgh4LVfE0qGTHfhW05rUFJhk2l1o4WoPQUb7M5AhFdhEqMTzw9HTrqZtsaSdCJWzzmbRRHDOurJ+JkKnttrGzcS2heodkEydCE5at5T7RFgJ5O2HLZxJ3+VyyUyTKrk7HEQvsKG9YL3Dl6oOVdZguPIBFyOJIzCuoUx+u1PxR1wDkj/Fls6UYctZSUTWC0vScCqNq8dKW/vc4Z28vXDQAeek3T87P9BN2PvX2I/y8FGeelkewHp/iPJrcH7PHEvMy3nq1K8ZWYKVJCKVK2RPE4/3U+hJpTY8XIRWRalm3UZmf7hktY1cK6vJjjMTGiitqZJisg3yayMFivJN8Jgq52q0UKV5uC2atbYU2fbz8GPecnn5Ka2DIVRzFNIpi4yZqzOSprqszPuRPc4w3wcDa/2ZkQ9Sz3V5KePkeqSU4kFeWo/CcBhc5LNiHbpjQNar+HOyFDjOAxO+VTp0mMiikm5cHLPqhzYSelb4TL2SOU6qGc5EdgRv7pszebWcMyWtfzOBpYaA1V4MeN4n2XNX9O9UtC+wJqxsk1vEQ8uJkLIx8kpU45DEYGtOinEltOFT2yooi4Psmj1qKRurDqGj47Bq+YP4thVMoWea+Jy/4ejxujJAC46JMsaCaXVY1OLV67c/vXz98ud3P7x79ebniXavfD2Z0s0vnRXlo5TOSdUjVk6vpRDccldobqzZtD+ZTawNn8NnhRWJ3KCIqGRePhkN1IxMOmhmhhfRijLpcrqJd0n0tgmDrFAXHqv1Kr3kA1H7dTrtNkSAdJbVTNMFoE8REQ3GNJd19Y6dk4YYtYWxvQ5SulYXo7WDRjXTMYo+ZzSEWkOWU8jbSPDiGvrxqejtRfNvsdoSvAe7fPNIkzYBIbAj5CEbBbX6xgiPdCYaH7Yt3bGYXBhpJgJSw7jYIJTGdEVLVk61OTID+z5MARpYmIvQJ69L+3PnlB6A99o0pERa+movf5TuHFkPZNfcKV3uVNwQmqjK32PbS9bYBB+jDcrQKebjUSaZW6Y3IgL+jLatJwTAnSmHIivoMu1PVXabVHhNCdyJMIhLGXNk8+P2mbLMvwxq3VSn/W26YEiXiidiXDGAS8Oc5Zcd1izNdP1WxjJNk12+swOY1X6q5rxsVA9hdkpbnquUccsm7NmWMq2bz8vK5jJ/p+ttY1kSxS0uRYDb0560qxHfWR4twK8Jl1FQVqr0ATwbNzQJLKjnp7IK21ryDZBZfu0twmjd8s5PYTn4ci9U6bNaN8FHPQMDcpYDlt/X+t9Cefhe1buTt0eNOv0x3h417gx7it1wx6ilmIzkvM+bdGw8A9MuM9q35dKWQ3UctTNLTwJzNvCe/WPoFM8mEh26dZi1DWBpgagdalIc5f6vs13j7payb4t415jglR6R3MigMSF4gc6CEeaRcglEq5KseCTZHpj2enfvo7tS0x7WuJxCpbLhMzs7IRqx44ZN8j3N9iQ/lNsUzQ135z7sbHRY4kNTy4OyHna23pOlsKdVY+7Bnvo6lnpAXTuquouCDptdGQhuWA2ddN7U8oHMVWsvnYEG2jk/H/a0BMBbupKVWNFd18hwZBnsA7xMb7vMssECV+DSwbttMRO8CEtzp4HP2Ta4ddwKSGmNqMG+BbGKF3SkV5lmj68Fz2mrmeEj5uOxZDM2e8qkBN7QpjnSUQOWnYZFQwW84WNsidJxsWpbNVYzmwJPh7Hfviw226xV2k7UWhlpHTqPEKOs0D1koe3c2Mkb0kCARytv4rISFFSZFFy94sXYuR7yBB/3YYFHX55gm2ClwHNr5mU5RjJKMcHk9HR4Cjqzvmtc4rViRNpDIwomaNt1kTEN86VUnJqywh1/8e75W6rUMCZOvkhvfVRROJ0WlmbXRR6tvQ/X0eIaBH2GislxFTbtt/G26GabyEHv5P48AyxsTJzbc9vVvjbqtqvTxehsRL/SFJz1znoH5Bzshbon82BvOzJWxmO+6pI/1fFkarc8a+ncWisHs4cRv8HgQr2a6x9CqpRxzU94XQnIsbMO/iTEOYhkFMt4vyeU94d81ecpZnbdyeRh1bxPzfE1/TLJGC9okf+foKkM/4/gfwA8GFMXA4R+Z95tpC5EnH47E5902nXzOd7kA40Qh0uJpe6FUHcRNoxovX7YmNqfPSbMAqyPq3pml1rST0q8OOOTeJWzjGF5b265Pp78ZSgYzrBfB/rIghqVBwSf//MlyPr3IV6Vfg/YQW1VPevXlHhxz2uYrtZihJ/fN8gPKd60ZBwcdNyDBjA+cADj+mTVz3JBrXuHt0ySdB4CqHkILi+dOcUf+GrCoQG23+fc8WEP+PREtPFzONrNr0A31cP+tBD6Jd9BJYnOPoSAl8rsqmmej8AfdrHS/flIUf3sCxcB2JOLpsxw4zKu/ojv3DIPnEQz2VQLovL4A/4AzUXthh2Jb0rL38/q+HM1YAzJpVE/xSKJHC0COt+hT6c/vA/Juof3o05ElWc+YI4lyRmnSSTHdndQG/1GzAMmz+f5d873QLCN862AVlNRC9w/pRUeNczlIRPAO/VCPPMtGSsAHiMp0Didh85hP3SGf3wsXr4FS+vHX+kXa/gOIHKLR/JYicopa/XPB+JqnczLso44GcvrzV09XPX7GOEWmZdK8aunt11OLmSB8RNOQ1lm/Y7TmdlciwQc54Uq459qko/27zWZAMu8OFVX/yJTiWd9UzZeSDYctEK6s+zmufqdjPqKcEVPX8rtxcXGl8FSlF10g1RjJT0gGML5oLwNy7wAo9rOmgpfwjWyerDvigdEj/cBjq2KQDEmHYykxy2uwmQT5qlBkOZNkShsh4NPpqXwrVgCmEt+Y5zSbEvZTIWGdJZHMvEHtLBl5QwmmmdUrI9bEq1giXHEEmlqZwfWuUCgjYumSqxN8IASqYjd0PRBpBn/7haPxT6ihC/6jd2Y55VIZ6kf8EAgNWu1NzDelgZr//xelTSWKunTzt86yHvESqINDZ7AF+P0o+6N1ZgyhXP6Hxr05edAfg7l54n8PJWfI9kMvp5JS7ltHLUqu+mPuZ8OyBhlsLjir/KpP7IeBycg4AZokePuAPwzwH/Qmu2jOYt2OQY0yZDtY9d3ddbdKUtxtvg/SNPTs5GyXlmgEof0z7s0bHmcjbQDnRrHn7vikGn1xy/v93PuTwnfUV37Z4PBeLTwvGFv3g9Hy4f6Z4clhe9qwj/QSr8Ihh982ediHWSZeMu13iG4VgGsiDA8fHwOrnXTDg6ex2H5McU4VEy7RGUWGPDG1ME6anOqmiRC2za0zWekt9YyIM2sR5mzuCsNJQvXKw/mAuLwVcy7Qh3+KbOSZ75p0KJVBSpDW+av1GUkKrNiLieI0r41zW4zjy/bwssiO+oePs/38cP38YZHCpE5Q8pkPR94PW/g9Z3O/ZkjVhr8iUrgVdvkdDyomtR7ENBqmFZlA6s8guUZP6v43ux+sCDuFjeX7+iXXjDdRH5dBFtwPkOfzUoqNBaCOBhwamSsEJo9eYdUWdNY1pd/FMGamb+kOWNXbIYiwWiKi18quXvJ1DpXnmxzSusiCm1VloNOm9QWRJeqJZEFDTh3q/kCtVny2Kf8IYNhMCYXBfuMRuZyghDz7xu1ObKbg/8PtO1UoVd8AAA='


def run_cmd(argv, cwd=None, timeout=300, env=None):
    return subprocess.run(
        argv, cwd=cwd, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, env=env,
    )


def find_modelarts_script():
    home = Path.home()
    for base in (
        home / ".codex/plugins/cache/lingqulab/modelarts-worker-ssh",
        home / ".codex/.tmp/marketplaces/lingqulab/plugins/modelarts-worker-ssh",
    ):
        if base.exists():
            hits = sorted(base.rglob("modelarts_workers.py"), reverse=True)
            if hits:
                return hits[0]
    raise RuntimeError("modelarts_workers.py not found")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    job_file = Path(args["job_file"])
    user = args["user"]
    green_repo = Path(args["green_repo"])
    modes = args.get("modes", ["plain", "d7"])
    sdk_candidates = args.get("sdk_candidates", [])

    ma_script = find_modelarts_script()
    result = {"steps": {}}

    # 1. Prepare green repo at exact BASE_COMMIT and apply patch
    green_repo.parent.mkdir(parents=True, exist_ok=True)
    if not (green_repo / ".git").exists():
        r = run_cmd(["git", "clone", "-b", "codex/megamoe-pooled-combine", REPO_URL, str(green_repo)], timeout=180)
        if r.returncode != 0:
            result["steps"]["clone"] = {"rc": r.returncode, "out": r.stdout[-800:], "err": r.stderr[-800:]}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1
    else:
        r = run_cmd(["git", "-C", str(green_repo), "fetch", "origin", "codex/megamoe-pooled-combine"], timeout=120)
        if r.returncode != 0:
            result["steps"]["fetch"] = {"rc": r.returncode, "out": r.stdout[-800:], "err": r.stderr[-800:]}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1

    for git_argv in (
        ["git", "-C", str(green_repo), "checkout", "--detach", BASE_COMMIT],
        ["git", "-C", str(green_repo), "reset", "--hard", BASE_COMMIT],
        ["git", "-C", str(green_repo), "clean", "-fd"],
    ):
        r = run_cmd(git_argv, timeout=60)
        if r.returncode != 0:
            result["steps"]["reset"] = {"rc": r.returncode, "cmd": git_argv, "err": r.stderr[-800:]}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1

    patch_bytes = gzip.decompress(base64.b64decode(PATCH_B64))
    with tempfile.NamedTemporaryFile(delete=False, suffix=".patch") as tf:
        tf.write(patch_bytes)
        patch_path = Path(tf.name)
    try:
        r = run_cmd(["git", "-C", str(green_repo), "apply", "--whitespace=nowarn", str(patch_path)], timeout=60)
        if r.returncode != 0:
            result["steps"]["apply"] = {"rc": r.returncode, "out": r.stdout[-800:], "err": r.stderr[-800:]}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1
    finally:
        patch_path.unlink(missing_ok=True)

    diff_stat = run_cmd(["git", "-C", str(green_repo), "diff", "--stat"], timeout=30).stdout.strip()
    result["steps"]["repo_prepare"] = {"ok": True, "base": BASE_COMMIT, "diff_stat": diff_stat}

    # 2. Upload repo to ModelArts NFS using modelarts_workers.py upload --kind repo
    p_up = run_cmd(
        [sys.executable, str(ma_script), "upload", "--input", str(job_file),
         "--src", str(green_repo), "--kind", "repo", "--user", user, "--json", "--timeout", "300"],
        timeout=330,
    )
    up_out = p_up.stdout.strip()
    result["steps"]["upload"] = {
        "rc": p_up.returncode,
        "data": json.loads(up_out) if up_out.startswith("{") else up_out[-1000:],
        "err": p_up.stderr[-600:] if p_up.returncode != 0 else "",
    }
    if p_up.returncode != 0:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1

    # 3. Inspect TileXR SDKs + build requested modes on worker-0
    modes_str = " ".join(modes)
    sdk_str = " ".join(sdk_candidates)
    remote_build = (
        "set -e\n"
        f"REPO=/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend\n"
        'cd "$REPO"\n'
        'TILEXR_PREFIX=""\n'
        f"for cand in {sdk_str}; do\n"
        '  echo "SDK_CAND=$cand"\n'
        '  if [ -f "$cand/include/tilexr/comm/api.h" ] && [ -f "$cand/lib64/libtile-comm.so" ]; then\n'
        '    has_ord=$(grep -c TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION "$cand/include/tilexr/comm/udma/types.h" "$cand/include/tilexr/comm/udma/device/api.h" 2>/dev/null | awk -F: \'{s+=$2} END{print s+0}\')\n'
        '    has_ag=$(nm -D "$cand/lib64/libtile-comm.so" 2>/dev/null | grep -c HostAllGatherTimeout || true)\n'
        '    echo "SDK_CHECK=$cand ordered=$has_ord allgather=$has_ag"\n'
        '    if [ -z "$TILEXR_PREFIX" ] && [ "$has_ord" -gt 0 ] && [ "$has_ag" -gt 0 ]; then\n'
        '      TILEXR_PREFIX="$cand"\n'
        '    fi\n'
        '  fi\n'
        'done\n'
        'echo "SELECTED_TILEXR=$TILEXR_PREFIX"\n'
        'test -n "$TILEXR_PREFIX"\n'
        'export TILEXR_PREFIX\n'
        'for envsh in /usr/local/Ascend/cann-9.3.0*/set_env.sh /usr/local/Ascend/cann-9.2.2/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh; do\n'
        '  if [ -f "$envsh" ]; then\n'
        '    echo "SOURCING_CANN=$envsh"\n'
        '    source "$envsh"\n'
        '    break\n'
        '  fi\n'
        'done\n'
        'echo "ASCEND_HOME_PATH=$ASCEND_HOME_PATH"\n'
        'echo "ROOTINFO_HINT=$(find /mnt/sfsturbo/tilexr -maxdepth 5 -iname \'*rootinfo*\' 2>/dev/null | head -n 10 | tr \'\\n\' \',\')"\n'
        'export COMBINE_SEND_WORKERS=0\n'
        'export COMBINE_SLICE_CHANNELS=0\n'
        f'for m in {modes_str}; do\n'
        '  echo "=== BUILDING $m ==="\n'
        '  python3 tests/megamoe_pooled/run_combine_profile.py build --mode "$m"\n'
        '  cat ".build/pooled_combine_profile/$m/build.json"\n'
        'done\n'
    )
    p_bld = run_cmd(
        [sys.executable, str(ma_script), "exec", "--input", str(job_file),
         "--workers", "worker-0", "--cmd", remote_build, "--json", "--timeout", "300"],
        timeout=330,
    )
    bld_raw = p_bld.stdout.strip()
    bld_json = json.loads(bld_raw) if bld_raw.startswith("{") else {"raw": bld_raw[-1500:], "err": p_bld.stderr[-800:]}
    w0 = bld_json["workers"][0] if isinstance(bld_json, dict) and bld_json.get("workers") else bld_json
    result["steps"]["build_worker0"] = {
        "rc": p_bld.returncode,
        "ok": w0.get("ok") if isinstance(w0, dict) else False,
        "exit_code": w0.get("exit_code") if isinstance(w0, dict) else None,
        "stdout": (w0.get("stdout") or "")[-4000:] if isinstance(w0, dict) else str(w0)[-2000:],
        "stderr": (w0.get("stderr") or "")[-2000:] if isinstance(w0, dict) else "",
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if (p_bld.returncode == 0 and isinstance(w0, dict) and w0.get("ok")) else 1


if __name__ == "__main__":
    sys.exit(main())
