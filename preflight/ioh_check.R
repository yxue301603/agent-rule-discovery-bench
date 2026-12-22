# Independent R reading of the exact archived data. Only two original
# target-setting functions are sourced. The summary table is built with base R.
options(digits=17, scipen=10)
ioh <- readLines("/refs/legacy-IOHanalyzer.R", warn=FALSE)
stats_source <- readLines("/refs/legacy-stats.R", warn=FALSE)
IOHanalyzer_env <- new.env()
eval(parse(text=sprintf("options(%s)", sub(",$","",trimws(ioh[35])))))
stopifnot(getOption("IOHanalyzer.quantiles")[1] == 0.02)
eval(parse(text=ioh[74:81]))
eval(parse(text=stats_source[499:507]))
last_row <- function(ds) {
  x <- ds$FV[nrow(ds$FV),,drop=TRUE]
  stopifnot(all(as.numeric(x)==as.numeric(attr(ds,"finalFV"))))
  x
}
get_FV_summary <- function(dsList, runtime) {
  stopifnot(is.infinite(runtime),length(dsList)>0)
  out <- t(vapply(dsList, function(ds) IOHanalyzer_env$C_quantile(last_row(ds)), numeric(9)))
  colnames(out) <- paste0(getOption("IOHanalyzer.quantiles")*100,"%")
  as.data.frame(out,check.names=FALSE)
}
dest <- "/out/ioh-R.csv"
stopifnot(!file.exists(dest))
out <- file(dest,"w")
writeLines("file,n,f,methods,observations,instance_panel,unknown_runtime,over_limit,maximum,analyzer_target",out)
for (fn in c("history-5456073.rds","history-b424da9.rds","ioh-archive.rds")){
  d <- readRDS(paste0("/refs/",fn))
  rows <- split(seq_along(d),sapply(d,function(x) paste(attr(x,"DIM"),attr(x,"funcId"),sep="_")))
  stopifnot(length(rows)==4*23)
  for (ids in rows){
    active <- unclass(d)[ids]
    n <- as.integer(attr(active[[1]],"DIM"))
    f <- as.integer(attr(active[[1]],"funcId"))
    observed <- unlist(lapply(active,last_row),use.names=FALSE)
    times <- unlist(lapply(active, function(x) attr(x,"maxRT")))
    panel <- unique(sapply(active,function(x) paste(attr(x,"instance"),collapse="-")))
    stopifnot(length(panel)==1, length(times)==length(observed))
    # No inferred targets for n=16 or n=100.
    target <- if (n %in% c(64,625)) sprintf("%.17g",get_target_FV(active)) else ""
    limit <- (if(n==625) 5 else 100)*n*n
    writeLines(paste(c(fn,n,f,length(ids),length(observed),panel,sum(is.na(times)),
                       sum(times>limit,na.rm=TRUE),sprintf("%.17g",max(observed)),target),collapse=","),out)
  }
  message(fn," ",length(d))
}
close(out)
