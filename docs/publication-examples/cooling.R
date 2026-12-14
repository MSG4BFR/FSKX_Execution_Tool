# Synthetic cooling curve with a known half-time.
library(R6)
Cooling <- R6Class("Cooling", public = list(
  half_time = NULL,
  initialize = function(params) self$half_time <- params$half_time,
  predict = function(minutes) 20 + 64 * 2^(-minutes / self$half_time)
))
model <- Cooling$new(jsonlite::fromJSON("inputs.json"))
minutes <- read.csv("times.csv")$minute
writeLines(c("minute,temperature", sprintf("%d,%.8f", minutes, model$predict(minutes))),
           "result.csv")
