# Use the released function bodies, with the Naive2 branch alone.
# Input mount contains original histories only. No competition targets.
options(warn=1,digits=17,scipen=18)
source("/refs/forecast/naive.R")
original <- readLines("/refs/m4-official.R", warn=FALSE)
stopifnot(grepl("f3 <- naive",original[118],fixed=TRUE))
eval(parse(text=original[17:100]))
# Evaluate the original seasonal adjustment and f3, skipping the unrelated
# random data generation and baseline models f1, f2, f4 to f8.
eval(parse(text=c(original[102:114],original[118],"return(f3)","}")))
freqs <- c(Yearly=1,Quarterly=4,Monthly=12,Weekly=1,Daily=1,Hourly=24)
horizons <- c(Yearly=6,Quarterly=8,Monthly=18,Weekly=13,Daily=14,Hourly=48)
for(name in names(freqs)) {
  fh <- horizons[[name]]
  dest <- paste0("/out/",name,".csv")
  stopifnot(!file.exists(dest))
  out <- file(dest, open="w")
  contents <- readLines(paste0("/data/",name,"Train.csv"),warn=FALSE)[-1]
  writeLines(paste(c("id","n","smape","mase",paste0("dev",1:fh),paste0("full",1:fh)),collapse=","),out)
  for(line in contents) {
    row <- strsplit(gsub('"','',sub(",+$","",line),fixed=TRUE),",",fixed=TRUE)[[1]]
    x <- as.numeric(row[-1])
    stopifnot(all(is.finite(x)))
    full <- ts(x,frequency=freqs[[name]])
    fit <- ts(head(x,-fh),frequency=freqs[[name]])
    dev <- tail(x,fh)
    dev_pred <- as.numeric(Benchmarks(fit,fh))
    full_pred <- as.numeric(Benchmarks(full,fh))
    sm <- mean(smape_cal(dev,dev_pred))
    ma <- mean(mase_cal(fit,dev,dev_pred))
    nums <- c(sm,ma,dev_pred,full_pred)
    writeLines(paste(c(row[1],length(x),sprintf("%.17g",nums)),collapse=","),out)
  }
  close(out)
  message(name," ",length(contents))
}
