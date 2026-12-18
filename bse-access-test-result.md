# BSE access test from GitHub Actions

Run at 2026-12-18T07:43:55.308306+00:00 UTC on a GitHub-hosted ubuntu-latest runner.

| Test | Status | Bytes read | Seconds |
|---|---|---|---|
| BSE scrip master (ListofScripData) | 200 | 200000 | 0.88 |
| BSE announcements/results (AnnSubCategoryGetData, ASM Technologies 526433) | 403 | 426 | 0.15 |
| BSE scrip header (getScripHeaderData, 526433) | 200 | 1171 | 0.4 |
| BSE bhavcopy 17 Dec 2026 (known-good control) | 200 | 200000 | 0.72 |
| NSE equity master (control) | 403 | 421 | 0.04 |
| NSE annual reports API, SENCO (control) | 403 | 401 | 0.04 |
| SEBI public issues page (control) | 200 | 6035 | 1.18 |

## Previews

### BSE scrip master (ListofScripData)
- URL: https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w?segment=Equity&status=Active
- Status: 200  Content-Type: application/json; charset=utf-8
- Preview: `[{"SCRIP_CD":"500002","Scrip_Name":"ABB India Ltd","Status":"Active","GROUP":"A","FACE_VALUE":"2.00","ISIN_NUMBER":"INE117A01022","INDUSTRY":null,"scrip_id":"ABB","Segment":"Equity","NSURL":"https://www.bseindia.com/stock-share-price/abb-india-ltd/abb/500002/","Issuer_Name":"ABB India Limited","Mktc`

### BSE announcements/results (AnnSubCategoryGetData, ASM Technologies 526433)
- URL: https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?pageno=1&strCat=Result&strPrevDate=20260401&strScrip=526433&strSearch=P&strToDate=20260731&strType=C&subcategory=-1
- Status: 403  Content-Type: text/html
- Preview: `<HTML><HEAD> <TITLE>Access Denied</TITLE> </HEAD><BODY> <H1>Access Denied</H1>   You don't have permission to access "http&#58;&#47;&#47;api&#46;bseindia&#46;com&#47;BseIndiaAPI&#47;api&#47;AnnSubCategoryGetData&#47;w&#63;" on this server.<P> Reference&#32;&#35;18&#46;aa813217&#46;1797579820&#46;254`

### BSE scrip header (getScripHeaderData, 526433)
- URL: https://api.bseindia.com/BseIndiaAPI/api/getScripHeaderData/w?Debtflag=&scripcode=526433&seriesid=
- Status: 200  Content-Type: application/json; charset=utf-8
- Preview: `{"CurrRate":{"LTP":"7013.60","Chg":"-166.90","PcChg":"-2.32","D_Cpricelink":"","IssueChgVal":"","IssueChgPC":""},"Cmpname":{"FullN":"ASM Technologies Ltd","ShortN":"asmtec","SeriesN":"ASM Technologies Ltd","SEOUrlEQ":"/stock-share-price/asm-technologies-ltd/asmtec/526433/","SEOUrlDR":"/stock-share-p`

### BSE bhavcopy 17 Dec 2026 (known-good control)
- URL: https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_20261217_F_0000.CSV
- Status: 200  Content-Type: application/octet-stream
- Preview: `TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rs`

### NSE equity master (control)
- URL: https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv
- Status: 403  Content-Type: text/html
- Preview: `<HTML><HEAD> <TITLE>Access Denied</TITLE> </HEAD><BODY> <H1>Access Denied</H1>   You don't have permission to access "http&#58;&#47;&#47;nsearchives&#46;nseindia&#46;com&#47;content&#47;equities&#47;EQUITY&#95;L&#46;csv" on this server.<P> Reference&#32;&#35;18&#46;4ddfda17&#46;1797579828&#46;fb0808`

### NSE annual reports API, SENCO (control)
- URL: https://www.nseindia.com/api/annual-reports?index=equities&symbol=SENCO
- Status: 403  Content-Type: text/html
- Preview: `<HTML><HEAD> <TITLE>Access Denied</TITLE> </HEAD><BODY> <H1>Access Denied</H1>   You don't have permission to access "http&#58;&#47;&#47;www&#46;nseindia&#46;com&#47;api&#47;annual&#45;reports&#63;" on this server.<P> Reference&#32;&#35;18&#46;244e4e68&#46;1797579830&#46;28ae8974 <P>https&#58;&#47;&`

### SEBI public issues page (control)
- URL: https://www.sebi.gov.in/filings/public-issues.html
- Status: 200  Content-Type: text/html; charset=UTF-8
- Preview: `<!DOCTYPE html> <html lang="en"> <head> 	<meta charset="utf-8" /> 	<meta name="lang" content="en" /> 	<title>SEBI | Filings - Public Issues</title>     <meta name="title" content="SEBI | Filings - Public Issues" />     <meta name="description" content="Securities and Exchange Board of India is made `
