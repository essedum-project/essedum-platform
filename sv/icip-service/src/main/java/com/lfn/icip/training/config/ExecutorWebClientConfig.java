package com.lfn.icip.training.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.client.reactive.ReactorClientHttpConnector;
import org.springframework.web.reactive.function.client.WebClient;

import io.netty.channel.ChannelOption;
import reactor.netty.http.client.HttpClient;

/** WebClient used for ICIP -> training executor calls. Tight timeouts so a slow executor never stalls admission. */
@Configuration
public class ExecutorWebClientConfig {

	@Bean("trainingExecutorWebClient")
	public WebClient trainingExecutorWebClient(WebClient.Builder builder, TrainingProperties props) {
		HttpClient http = HttpClient.create()
				.option(ChannelOption.CONNECT_TIMEOUT_MILLIS, (int) props.getExecutorConnectTimeout().toMillis())
				.responseTimeout(props.getExecutorReadTimeout());
		return builder.clientConnector(new ReactorClientHttpConnector(http)).build();
	}
}
